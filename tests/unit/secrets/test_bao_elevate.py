"""devbox bao-elevate (#125) against a fake bao-broker and a fake OpenBao or Vault HTTP API."""
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

CLI = str(Path(__file__).resolve().parents[3] / 'app' / 'cli.py')
BASELINE = 'hvs.BASELINE-secret'
WRAP = 'hvs.WRAP-secret'
ELEVATED = 'hvs.ELEVATED-secret'


class Fake(ThreadingHTTPServer):
    """One server playing both the broker and OpenBao or Vault; paths don't overlap."""
    daemon_threads = True

    def __init__(self):
        super().__init__(('127.0.0.1', 0), Handler)
        self.calls = []
        self.final = {'status': 'approved', 'wrap_token': WRAP, 'ttl': '1h'}
        self.pending_rounds = 0
        self.unwrap_ok = True
        self.kv = {}  # KV v2 secrets under the `secret/` mount, by path below it
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f'http://127.0.0.1:{self.server_address[1]}'


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, body):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def handle_any(self):
        n = int(self.headers.get('Content-Length') or 0)
        body = json.loads(self.rfile.read(n) or b'{}')
        self.server.calls.append((self.command, self.path, dict(self.headers), body))
        if self.path == '/v1/auth/kubernetes/login':
            if body == {'role': 'devbox', 'jwt': 'sa-jwt'}:
                return self.reply(200, {'auth': {'client_token': BASELINE}})
            return self.reply(400, {'errors': ['invalid role name "%s"' % body.get('role')]})
        if self.path.startswith('/v1/sys/internal/ui/mounts/secret/'):
            return self.reply(200, {'data': {'path': 'secret/', 'type': 'kv', 'options': {'version': '2'}}})
        if self.path.startswith('/v1/secret/data/'):
            data = self.server.kv.get(self.path[len('/v1/secret/data/'):])
            if self.headers.get('X-Vault-Token') != ELEVATED:
                return self.reply(403, {'errors': ['permission denied']})
            return self.reply(200, {'data': {'data': data}}) if data is not None else self.reply(404, {'errors': []})
        if self.path.startswith('/v1/sys/wrapping/unwrap'):
            if self.server.unwrap_ok and self.headers.get('X-Vault-Token') == WRAP:
                return self.reply(200, {'auth': {'client_token': ELEVATED}})
            return self.reply(400, {'errors': ['wrapping token is not valid or does not exist']})
        if self.headers.get('Authorization') != f'Bearer {BASELINE}':
            return self.reply(401, {'error': 'unauthorized'})
        if self.path == '/v1/requests':
            return self.reply(201, {'id': 'req1'})
        if self.path == '/v1/requests/req1/wait':
            if self.server.pending_rounds > 0:
                self.server.pending_rounds -= 1
                return self.reply(200, {'status': 'pending'})
            return self.reply(200, self.server.final)
        if self.path == '/v1/sessions/self/revoke':
            return self.reply(200, {'status': 'revoked'})
        self.reply(404, {'error': 'not found'})

    do_GET = do_POST = handle_any


@pytest.fixture
def env(tmp_path):
    fake = Fake()
    jwt = tmp_path / 'jwt'
    jwt.write_text('sa-jwt')
    state = tmp_path / 'state'
    home = tmp_path / 'home'
    home.mkdir()
    e = {'PATH': os.environ['PATH'], 'HOME': str(home), 'DEVBOX_STATE_DIR': str(state),
         'ZELLIJ_SESSION_NAME': 's1', 'DEVBOX_BAO_BROKER_URL': fake.url, 'BAO_ADDR': fake.url,
         'DEVBOX_BAO_K8S_ROLE': 'devbox', 'DEVBOX_BAO_JWT_FILE': str(jwt)}
    yield e, fake, tmp_path
    fake.shutdown()


def run(env, *args, timeout=30):
    return subprocess.run([sys.executable, CLI, 'devbox', 'bao-elevate', *args], env=env,
                          capture_output=True, text=True, timeout=timeout)


def token_file(tmp):
    return tmp / 'state' / 'sessions' / 's1' / 'bao-token'


def test_unconfigured_explains_itself(env):
    e, fake, tmp = env
    del e['DEVBOX_BAO_BROKER_URL']
    r = run(e, '--reason', 'x')
    assert r.returncode == 1
    assert 'DEVBOX_BAO_BROKER_URL' in r.stderr and 'not configured' in r.stderr
    assert fake.calls == []


def test_approved_writes_session_file_not_vault_token(env):
    e, fake, tmp = env
    fake.pending_rounds = 1
    r = run(e, '--reason', 'need prod secret', '--paths', 'secret/foo/*', '--ttl', '8h')
    assert r.returncode == 0, r.stderr
    f = token_file(tmp)
    assert f.read_text() == ELEVATED
    assert stat.S_IMODE(f.stat().st_mode) == 0o600
    assert not (tmp / 'home' / '.vault-token').exists()
    assert f'BAO_TOKEN=$(cat {f})' in r.stdout
    assert ELEVATED not in r.stdout + r.stderr and BASELINE not in r.stdout + r.stderr
    login = fake.calls[0]
    assert login[1] == '/v1/auth/kubernetes/login' and login[3] == {'role': 'devbox', 'jwt': 'sa-jwt'}
    assert 'X-Vault-Namespace' not in login[2] and 'X-Vault-Token' not in login[2]
    method, path, headers, body = fake.calls[1]
    assert (method, path) == ('POST', '/v1/requests')
    assert headers['Authorization'] == f'Bearer {BASELINE}' and headers['X-Devbox-Session'] == 's1'
    assert body == {'reason': 'need prod secret', 'paths': ['secret/foo/*'], 'ttl': '8h'}
    waits = [c for c in fake.calls if c[1] == '/v1/requests/req1/wait']
    assert len(waits) == 2 and all(c[2]['X-Devbox-Session'] == 's1' for c in waits)
    assert [c for c in fake.calls if 'unwrap' in c[1]][0][2]['X-Vault-Token'] == WRAP


@pytest.mark.parametrize('final,text', [
    ({'status': 'denied'}, 'denied'),
    ({'status': 'expired', 'error': 'no answer'}, 'expired'),
])
def test_denied_or_expired_exits_nonzero(env, final, text):
    e, fake, tmp = env
    fake.final = final
    r = run(e, '--reason', 'x')
    assert r.returncode == 1 and text in r.stderr
    assert not token_file(tmp).exists()


def test_timeout_exits_nonzero(env):
    e, fake, tmp = env
    fake.pending_rounds = 99
    r = run(e, '--reason', 'x', '--timeout', '0')
    assert r.returncode == 1 and 'timed out' in r.stderr
    assert not token_file(tmp).exists()


def test_unwrap_failure_warns_and_revokes(env):
    e, fake, tmp = env
    fake.unwrap_ok = False
    r = run(e, '--reason', 'x')
    assert r.returncode == 1
    assert 'intercepted' in r.stderr
    assert any(c[1] == '/v1/sessions/self/revoke' for c in fake.calls)
    assert not token_file(tmp).exists()
    assert WRAP not in r.stdout + r.stderr


def test_broker_rejection_is_reported(env):
    e, fake, tmp = env
    e['DEVBOX_BAO_BROKER_URL'] = fake.url + '/nope'
    r = run(e, '--reason', 'x')
    assert r.returncode == 1 and 'broker refused' in r.stderr


def test_revoke_calls_broker_and_deletes_file(env):
    e, fake, tmp = env
    f = token_file(tmp)
    f.parent.mkdir(parents=True)
    f.write_text(ELEVATED)
    r = run(e, '--revoke')
    assert r.returncode == 0, r.stderr
    assert not f.exists()
    assert any(c[1] == '/v1/sessions/self/revoke' for c in fake.calls)


def test_exec_uses_session_file(env):
    e, fake, tmp = env
    f = token_file(tmp)
    f.parent.mkdir(parents=True)
    f.write_text(ELEVATED)
    r = run(e, '--exec', '--', 'sh', '-c', 'echo $BAO_TOKEN $VAULT_TOKEN')
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == [ELEVATED, ELEVATED]
    assert fake.calls == []


def test_exec_without_token_fails(env):
    e, fake, tmp = env
    r = run(e, '--exec', '--', 'true')
    assert r.returncode == 1 and 'no elevated token' in r.stderr


def test_reason_with_exec_elevates_then_runs(env):
    e, fake, tmp = env
    r = run(e, '--reason', 'x', '--exec', '--', 'sh', '-c', 'echo $BAO_TOKEN')
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == ELEVATED


@pytest.mark.parametrize('provider', ['openbao', 'vault'])
def test_namespace_goes_on_the_login_and_the_unwrap(env, provider):
    e, fake, tmp = env
    e.update({'DEVBOX_SECRETS_PROVIDER': provider, 'DEVBOX_SECRETS_NAMESPACE': 'admin/team-a'})
    if provider == 'vault':
        e['VAULT_ADDR'] = e.pop('BAO_ADDR')
    r = run(e, '--reason', 'x', '--exec', '--', 'sh', '-c', 'echo $VAULT_NAMESPACE $BAO_NAMESPACE')
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ['admin/team-a', 'admin/team-a']
    secrets_calls = [c for c in fake.calls if c[1].startswith(('/v1/auth/', '/v1/sys/'))]
    assert [c[1] for c in secrets_calls] == ['/v1/auth/kubernetes/login', '/v1/sys/wrapping/unwrap']
    assert all(c[2]['X-Vault-Namespace'] == 'admin/team-a' for c in secrets_calls)
    assert not any('X-Vault-Namespace' in c[2] for c in fake.calls if c not in secrets_calls)


def test_login_refusal_names_the_provider_and_hides_the_jwt(env):
    e, fake, tmp = env
    e.update({'DEVBOX_SECRETS_PROVIDER': 'vault', 'DEVBOX_BAO_K8S_ROLE': 'other'})
    r = run(e, '--reason', 'x')
    assert r.returncode == 1
    assert 'Vault login failed (400): invalid role name "other"' in r.stderr and 'sa-jwt' not in r.stderr


def test_vault_without_an_address_says_so(env):
    e, fake, tmp = env
    del e['BAO_ADDR']
    e['DEVBOX_SECRETS_PROVIDER'] = 'vault'
    r = run(e, '--reason', 'x')
    assert r.returncode == 1 and 'no Vault address' in r.stderr
    assert fake.calls == []

