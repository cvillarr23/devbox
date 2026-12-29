"""Provider key references (devbox.store.providers.parse_ref) resolved, checked, and a pasted key
saved to the user's or devbox's own OpenBao or Vault path, or to the Keychain on macOS.

`bao:` references are read over HTTP from KV v2. A personal path ({entity}) is read with this home's
token (~/.vault-token), the one the dashboard's login writes. Any other path is read with the pod's own
service account when it has one (service_login), else also with the user's token. A path below devbox's own
(`provider_path`) is only ever read with the service account. A refused read is never tried again with the
other login. When the logins live on a remote environment, the gateway runs
operation() there through the helper's `provider-key` operation. That is why this module stays
free of aiohttp and of anything outside the helper bundle, and runs on Python 3.10.

Only resolve() returns a key. No error message, log line or operation result carries one.
"""
import json
import os
import urllib.error
import urllib.request

from devbox.secrets import bao_elevate, keychain, service_login, vault_token
from devbox.store import providers

TIMEOUT = 10
# What a provider with key `none` (local Ollama) is sent: Claude Code wants a non-empty token.
NO_KEY = 'devbox-no-key'
MAX_KEY = 4096
# The two logins a `bao:` reference can be read with.
USER, SERVICE = 'user', 'service'


class KeyRefError(RuntimeError):
    """A reference that didn't resolve. The message names the reference and the fix, never a key."""


class KeyMissing(KeyRefError):
    """The reference is fine, but nothing is stored there yet."""


class Bao:
    """One OpenBao or Vault server, as this home's user login and this pod's service account see it. ROLE is the
    Kubernetes role to log in with; empty means this machine's own setting. PROVIDER_PATH is devbox's own path for
    provider keys, if it has one."""

    def __init__(self, addr='', namespace='', label='OpenBao', role='', provider_path=''):
        self.addr, self.namespace, self.label = addr.rstrip('/'), namespace, label
        self.role, self.provider_path = service_login.role_or_own(role), provider_path
        self._entity = None

    def login_for(self, path):
        """The login PATH is read with: the user's for a personal path, the service account below devbox's own path,
        else the service account where there is one."""
        if providers.ENTITY in path:
            return USER
        if self.provider_path and path.startswith(self.provider_path + '/'):
            return SERVICE
        return SERVICE if service_login.available(self.role) else USER

    def call(self, method, path, body=None, login=USER):
        """(status, parsed JSON) for /v1/PATH with LOGIN. 4xx and 5xx are returned; no login or no server is a
        KeyRefError."""
        if not self.addr:
            raise KeyRefError('%s is not configured: set the [secrets] address in Settings' % self.label)
        if login == SERVICE:
            return self._call_as_service(method, path, body)
        token = vault_token.read_token()
        if not token:
            raise KeyRefError('not logged in to %s: log in from the dashboard' % self.label)
        return self._send(method, path, body, token)

    def _call_as_service(self, method, path, body):
        """A refused token that was reused may have been revoked, so one new login is tried."""
        token, reused = self._service_token()
        status, answer = self._send(method, path, body, token)
        if status in (401, 403) and reused:
            token, _ = self._service_token(refused=token)
            status, answer = self._send(method, path, body, token)
        return status, answer

    def _service_token(self, refused=None):
        if not self.role:
            raise KeyRefError("devbox's own path is read with its service account, and no Kubernetes role is set "
                              '(secrets.k8s_role)')
        try:
            return service_login.token(self.addr, self._namespace_header(), self.role, self.label, refused)
        except bao_elevate.ElevateError as exc:
            raise KeyRefError('%s could not log in: %s' % (self._service_name(), exc)) from None

    def _service_name(self):
        return 'the service account (role %s)' % self.role

    def _namespace_header(self):
        return {'X-Vault-Namespace': self.namespace} if self.namespace else {}

    def refusal(self, path, login):
        """The KeyRefError for a 401 or 403 on PATH: which login was refused, and the fix."""
        if login == SERVICE:
            return KeyRefError("%s is denied %s: check the role's %s policy" % (self._service_name(), path, self.label))
        status, _ = self.call('GET', 'auth/token/lookup-self')
        if status in (401, 403):
            return self._expired()
        return KeyRefError('permission denied for %s with your login: check your %s policy' % (path, self.label))

    def _expired(self):
        return KeyRefError('the %s login has expired: log in again from the dashboard' % self.label)

    def _send(self, method, path, body, token):
        headers = {'X-Vault-Token': token, **self._namespace_header()}
        data = None if body is None else json.dumps(body).encode()
        if data is not None:
            headers['Content-Type'] = 'application/json'
        request = urllib.request.Request('%s/v1/%s' % (self.addr, path), data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                return response.status, _json(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, _json(exc.read())
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise KeyRefError('%s is unreachable (%s)' % (self.label, type(exc).__name__)) from None

    def entity(self):
        """The token's identity entity id, which fills {entity} in a personal path."""
        if self._entity is None:
            status, body = self.call('GET', 'auth/token/lookup-self')
            if status in (401, 403):
                raise self._expired()
            if status != 200:
                raise KeyRefError('%s token lookup failed (%s)' % (self.label, status))
            self._entity = str((body.get('data') or {}).get('entity_id') or '')
            if not self._entity:
                raise KeyRefError('this %s token has no identity entity (a root or orphan token); '
                                  'log in from the dashboard instead' % self.label)
        return self._entity

    def kv_path(self, path):
        """(mount, path below it) of a KV v2 secret, with {entity} filled in; asked the way the CLIs ask it."""
        login = self.login_for(path)
        if providers.ENTITY in path:
            path = path.replace(providers.ENTITY, self.entity())
        status, body = self.call('GET', 'sys/internal/ui/mounts/' + path, login=login)
        if status in (401, 403):
            raise self.refusal(path, login)
        info = body.get('data') or {}
        mount = info.get('path') or ''
        if status != 200 or (info.get('options') or {}).get('version') != '2' or not path.startswith(mount) or not mount:
            raise KeyRefError('%s is not in a KV v2 mount (%s)' % (path, status))
        return mount, path[len(mount):]


def _json(raw):
    try:
        body = json.loads(raw or b'{}')
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _errors(body):
    errors = body.get('errors')
    return '; '.join(str(e) for e in errors)[:300] if isinstance(errors, list) else ''


def resolve(ref, bao=None):
    """The key REF points at. A failure is a KeyRefError naming the reference and how to fix it."""
    try:
        return _resolve(ref, bao or Bao())
    except KeyRefError as exc:
        raise type(exc)('%s: %s' % (ref or 'no key', exc)) from None


def _resolve(ref, bao):
    parsed = providers.parse_ref(ref)
    if parsed is None:
        raise KeyMissing('this provider has no key yet; add one in Settings, Providers')
    if parsed[0] == 'none':
        return NO_KEY
    if parsed[0] == 'env':
        value = os.environ.get(parsed[1], '')
        if not value:
            raise KeyMissing("%s is not set in the gateway's environment; set it and restart devbox" % parsed[1])
        return value
    if parsed[0] == 'keychain':
        return _read_keychain(parsed[1])
    return _read(bao, *parsed[1:])


def _read_keychain(service):
    try:
        return keychain.read(service)
    except keychain.Missing as exc:
        raise KeyMissing(str(exc)) from None
    except keychain.Failed as exc:
        raise KeyRefError(str(exc)) from None


def _read(bao, path, field):
    login = bao.login_for(path)
    mount, rest = bao.kv_path(path)
    status, body = bao.call('GET', '%sdata/%s' % (mount, rest), login=login)
    if status == 404:
        raise KeyMissing('nothing is stored at %s%s yet' % (mount, rest))
    if status in (401, 403):
        raise bao.refusal(mount + rest, login)
    if status != 200:
        raise KeyRefError('reading %s%s failed (%s): %s' % (mount, rest, status, _errors(body)))
    value = ((body.get('data') or {}).get('data') or {}).get(field)
    if not isinstance(value, str) or not value:
        raise KeyMissing('%s%s has no %s field' % (mount, rest, field))
    return value


def check(refs, bao=None):
    """{ref: {'state': found | missing | none | error, 'detail': text}}, for the Settings badges. A bao: reference
    also has the `login` it is read with, user or service. The keys stay here."""
    bao = bao or Bao()
    return {ref: {**_state(ref, bao), **_login(ref, bao)} for ref in dict.fromkeys(refs)}


def _login(ref, bao):
    try:
        parsed = providers.parse_ref(ref)
    except ValueError:
        return {}
    return {'login': bao.login_for(parsed[1])} if parsed and parsed[0] == 'bao' else {}


def _state(ref, bao):
    try:
        providers.parse_ref(ref)
        if ref == 'none':
            return {'state': 'none', 'detail': 'No key needed'}
        _resolve(ref, bao)
        return {'state': 'found', 'detail': ''}
    except KeyMissing as exc:
        return {'state': 'missing', 'detail': str(exc)}
    except (KeyRefError, ValueError) as exc:
        return {'state': 'error', 'detail': str(exc)}


def write_pasted(ident, key, bao=None):
    """Save KEY for provider IDENT under devbox's own path when BAO has one, else the user's, and return the
    reference to it."""
    bao = bao or Bao()
    return _write(providers.own_ref(ident, bao.provider_path) or providers.personal_ref(ident), _pasted(key), bao)


def write_personal(ident, key, bao=None):
    """Save KEY under the user's own path for provider IDENT and return the reference to it."""
    return _write(providers.personal_ref(ident), _pasted(key), bao or Bao())


def _write(ref, key, bao, others=None, version=None):
    """Store KEY at REF beside the fields OTHERS and return REF. With VERSION, only if that is still the version there."""
    _, path, field = providers.parse_ref(ref)
    login = bao.login_for(path)
    mount, rest = bao.kv_path(path)
    options = {} if version is None else {'options': {'cas': version}}
    status, body = bao.call('POST', '%sdata/%s' % (mount, rest), {'data': {**(others or {}), field: key}, **options}, login)
    if status not in (200, 204):
        raise KeyRefError('saving the key to %s%s failed (%s): %s' % (mount, rest, status, _errors(body) or 'check your %s policy' % bao.label))
    return ref


def move_to_own(ident, bao):
    """Copy provider IDENT's key from the user's path to devbox's own, read it back, and return its new reference.
    The same key already there is a move that was cut short, and counts as done; another key there is kept."""
    personal, own = _both_refs(ident, bao)
    key = resolve(personal, bao)
    stored, version = _stored(own, bao)
    field = providers.PERSONAL_FIELD
    if stored.get(field) not in (None, '', key):
        raise KeyRefError('%s already holds a different key, which was kept; remove it or edit the provider to use it' % own)
    if stored.get(field) != key:
        _write(own, key, bao, stored, version)
    if resolve(own, bao) != key:
        raise KeyRefError('%s reads back differently from what was saved' % own)
    return own


def remove_personal(ident, bao):
    """Delete the user's copy of provider IDENT's key, all versions, if it is only the key devbox's own path holds."""
    personal, own = _both_refs(ident, bao)
    stored, _ = _stored(personal, bao)
    if stored != {providers.PERSONAL_FIELD: resolve(own, bao)}:
        raise KeyRefError('it holds something other than the moved key')
    mount, rest = bao.kv_path(providers.parse_ref(personal)[1])
    status, body = bao.call('DELETE', '%smetadata/%s' % (mount, rest))
    if status not in (200, 204):
        raise KeyRefError('deleting it failed (%s): %s' % (status, _errors(body) or 'check your %s policy' % bao.label))


def _both_refs(ident, bao):
    own = providers.own_ref(ident, bao.provider_path)
    if not own:
        raise KeyRefError("devbox has no path of its own for provider keys: set secrets.provider_path")
    return providers.personal_ref(ident), own


def _stored(ref, bao):
    """(fields, version) of the secret REF is in: no fields when there is none, with the version a first or a next
    write must name. A deleted secret keeps its version."""
    _, path, _ = providers.parse_ref(ref)
    login = bao.login_for(path)
    mount, rest = bao.kv_path(path)
    status, body = bao.call('GET', '%sdata/%s' % (mount, rest), login=login)
    if status in (401, 403):
        raise bao.refusal(mount + rest, login)
    if status not in (200, 404):
        raise KeyRefError('reading %s%s failed (%s): %s' % (mount, rest, status, _errors(body)))
    data = body.get('data') or {}
    return data.get('data') or {}, (data.get('metadata') or {}).get('version') or 0


def write_keychain(ident, key):
    """Save KEY in this Mac's Keychain for provider IDENT and return the reference to it."""
    service = providers.keychain_service(ident)
    try:
        keychain.write(service, _pasted(key))
    except (keychain.Missing, keychain.Failed) as exc:
        raise KeyRefError(str(exc)) from None
    return 'keychain:' + service


def _pasted(key):
    if not isinstance(key, str) or not key.strip() or len(key) > MAX_KEY or any(c.isspace() for c in key.strip()):
        raise ValueError('Paste the key on its own: one line, no spaces')
    return key.strip()


def from_request(settings):
    """The server a gateway's request names (secrets_config.for_helper)."""
    return Bao(settings.get('addr') or '', settings.get('namespace') or '', settings.get('label') or 'OpenBao',
               settings.get('role') or '', settings.get('provider_path') or '')


def operation(request):
    """The helper's `provider-key` operation, which the gateway also runs in-process when the login is its own:
    `check` the listed references, `write` a pasted key, `move` a provider's key from the user's path to devbox's
    own, or `remove-personal`, the copy a move left behind. A key never comes back."""
    bao = from_request(request)
    if request.get('action') == 'check':
        return {'keys': check(request['refs'], bao)}
    if request.get('action') == 'write':
        return {'ref': write_pasted(request['provider'], request['key'], bao)}
    if request.get('action') == 'move':
        return {'ref': move_to_own(request['provider'], bao)}
    if request.get('action') == 'remove-personal':
        remove_personal(request['provider'], bao)
        return {'removed': True}
    raise ValueError('Unknown provider-key action')
