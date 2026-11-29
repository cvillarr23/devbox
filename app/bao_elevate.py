"""`devbox bao-elevate`: ask the bao-broker for a phone-approved OpenBao token (#125).

Flow: log in with the pod's kubernetes baseline, POST a request to the broker,
long-poll until the approver answers, unwrap the response-wrapped token straight
against OpenBao and keep it in a session-local 0600 file. It is never written to
~/.vault-token, and the baseline token is never printed or stored.
"""
import json
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

import devbox_store as store

DEFAULT_JWT = '/etc/devbox-bao/token'
DEFAULT_BAO_ADDR = 'http://openbao.openbao.svc:8200'
ROUND_SECONDS = 30
TOTAL_SECONDS = 180
NOT_CONFIGURED = (
    'bao-elevate is not configured: set DEVBOX_BAO_BROKER_URL to the bao-broker API '
    '(for example http://bao-broker-api.bao-broker.svc:8080), and DEVBOX_BAO_K8S_ROLE to the '
    'kubernetes auth role of this devbox (the role bound to the namespace and service account devbox runs as). '
    'Without a broker there is nothing to elevate against.')


class ElevateError(RuntimeError):
    """A failure whose message is safe to print: it never carries a token."""


def broker_url():
    url = os.environ.get('DEVBOX_BAO_BROKER_URL', '').strip().rstrip('/')
    if not url:
        raise ElevateError(NOT_CONFIGURED)
    if urlsplit(url).scheme not in ('http', 'https') or not urlsplit(url).hostname:
        raise ElevateError('DEVBOX_BAO_BROKER_URL must be an http(s) URL')
    return url


def bao_addr():
    for key in ('BAO_ADDR', 'VAULT_ADDR', 'DEVBOX_BAO_ADDR'):
        if os.environ.get(key, '').strip():
            return os.environ[key].strip().rstrip('/')
    return DEFAULT_BAO_ADDR


def token_path(session):
    return os.path.join(store.session_dir(session), 'bao-token')


def write_token(session, token):
    """Atomically create the session's token file, readable only by its owner."""
    path = token_path(session)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix='.bao-token.')
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w') as f:
            f.write(token)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
    return path


def _http(method, url, headers, body=None, timeout=10):
    """(status, parsed JSON or {}) without raising on 4xx/5xx; network failure is ElevateError."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        **headers, **({'Content-Type': 'application/json'} if data is not None else {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    except (urllib.error.URLError, OSError) as exc:
        raise ElevateError(f'cannot reach {urlsplit(url).netloc}: {getattr(exc, "reason", exc)}')
    try:
        parsed = json.loads(raw) if raw else {}
    except ValueError:
        parsed = {}
    return status, parsed if isinstance(parsed, dict) else {}


def _error_text(body):
    err = body.get('error')
    if err is None and isinstance(body.get('errors'), list):
        err = '; '.join(str(e) for e in body['errors'])
    return str(err)[:300] if err else 'no error message'


def baseline_login():
    """The pod's kubernetes-auth baseline token, via `bao login`, without touching ~/.vault-token."""
    role = os.environ.get('DEVBOX_BAO_K8S_ROLE', '').strip()
    if not role:
        raise ElevateError(NOT_CONFIGURED)
    jwt = os.environ.get('DEVBOX_BAO_JWT_FILE', '').strip() or DEFAULT_JWT
    if not os.path.exists(jwt):
        raise ElevateError(f'no projected service-account token at {jwt}')
    # A stale BAO_TOKEN would be sent to the login endpoint; start clean.
    env = {k: v for k, v in os.environ.items() if k not in ('BAO_TOKEN', 'VAULT_TOKEN')}
    env['BAO_ADDR'] = bao_addr()
    try:
        done = subprocess.run(
            ['bao', 'login', '-method=kubernetes', '-no-store', '-token-only', f'role={role}', f'jwt=@{jwt}'],
            env=env, capture_output=True, text=True, timeout=30)
    except FileNotFoundError:
        raise ElevateError('the bao CLI is not installed')
    except subprocess.TimeoutExpired:
        raise ElevateError('bao login timed out')
    token = done.stdout.strip()
    if done.returncode != 0 or not token:
        raise ElevateError('bao login failed: ' + (done.stderr.strip().splitlines() or ['no output'])[-1][:300])
    return token


def _auth(baseline, session):
    return {'Authorization': f'Bearer {baseline}', 'X-Devbox-Session': session}


def request_elevation(broker, baseline, session, reason, paths, ttl):
    body = {'reason': reason, 'paths': paths}
    if ttl:
        body['ttl'] = ttl
    status, resp = _http('POST', f'{broker}/v1/requests', _auth(baseline, session), body)
    if status not in (200, 201) or not resp.get('id'):
        raise ElevateError(f'broker refused the request ({status}): {_error_text(resp)}')
    return resp['id']


def wait_for_decision(broker, baseline, session, request_id, total=TOTAL_SECONDS,
                      clock=time.monotonic, notify=lambda msg: None):
    """Long-poll in rounds until a final status; the wrap token is delivered once."""
    deadline = clock() + total
    while True:
        status, resp = _http('GET', f'{broker}/v1/requests/{request_id}/wait',
                             _auth(baseline, session), timeout=ROUND_SECONDS + 10)
        if status != 200:
            raise ElevateError(f'broker wait failed ({status}): {_error_text(resp)}')
        if resp.get('status') in ('approved', 'denied', 'expired'):
            return resp
        if clock() >= deadline:
            return {'status': 'timeout'}
        notify('waiting for approval...')


def unwrap(addr, wrap_token):
    """Redeem a response-wrapping token; the result is the elevated client token."""
    status, resp = _http('POST', f'{addr}/v1/sys/wrapping/unwrap', {'X-Vault-Token': wrap_token}, {})
    token = (resp.get('auth') or {}).get('client_token')
    if status != 200 or not token:
        raise ElevateError(_error_text(resp))
    return token


def revoke(broker, baseline, session):
    status, resp = _http('POST', f'{broker}/v1/sessions/self/revoke', _auth(baseline, session), {})
    if status != 200:
        raise ElevateError(f'broker revoke failed ({status}): {_error_text(resp)}')
    return resp.get('status', 'revoked')


def delete_token_file(session):
    try:
        os.unlink(token_path(session))
    except FileNotFoundError:
        return False
    return True


def run_revoke(session, out):
    broker = broker_url()
    baseline = baseline_login()
    try:
        result = revoke(broker, baseline, session)
    finally:
        delete_token_file(session)
    print(f'{result}; removed {token_path(session)}', file=out)


def run_elevate(session, reason, paths, ttl, out, total=TOTAL_SECONDS):
    """Returns the token file path on approval; raises ElevateError otherwise."""
    broker = broker_url()
    baseline = baseline_login()
    request_id = request_elevation(broker, baseline, session, reason, paths, ttl)
    print(f'request {request_id} sent; approve it on your phone (ntfy)', file=out)
    result = wait_for_decision(broker, baseline, session, request_id, total,
                               notify=lambda m: print(m, file=out))
    status = result['status']
    if status != 'approved':
        detail = {'timeout': f'no answer within {total}s'}.get(status) or result.get('error') or status
        raise ElevateError(f'elevation {status}: {detail}' if status != 'timeout' else f'elevation timed out: {detail}')
    if not result.get('wrap_token'):
        raise ElevateError('broker approved but sent no wrapping token')
    try:
        token = unwrap(bao_addr(), result['wrap_token'])
    except ElevateError as exc:
        # An unwrap failure means the wrap was used or expired: someone else may hold the token.
        print(f'WARNING: unwrap failed ({exc}); the wrapping token may have been intercepted. '
              'Revoking this session\'s elevation.', file=out)
        try:
            revoke(broker, baseline, session)
        except ElevateError as rev:
            print(f'WARNING: revoke failed too ({rev}); run `devbox bao-elevate --revoke`.', file=out)
        raise ElevateError('could not unwrap the elevated token')
    return write_token(session, token), result.get('ttl')


def exec_with_token(session, command):
    """Replace this process with COMMAND, with BAO_TOKEN/VAULT_TOKEN from the session file."""
    try:
        with open(token_path(session)) as f:
            token = f.read().strip()
    except FileNotFoundError:
        raise ElevateError('no elevated token for this session; run `devbox bao-elevate --reason ...` first')
    env = {**os.environ, 'BAO_TOKEN': token, 'VAULT_TOKEN': token, 'BAO_ADDR': bao_addr()}
    try:
        os.execvpe(command[0], command, env)
    except FileNotFoundError:
        raise ElevateError(f'command not found: {command[0]}')
