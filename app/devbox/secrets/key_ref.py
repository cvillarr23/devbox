"""Provider key references (devbox.store.providers.parse_ref) resolved, checked, and a pasted key
saved to the user's own OpenBao or Vault path, or to the Keychain on macOS.

`bao:` references are read over HTTP from KV v2 with this home's token (~/.vault-token), the one
the dashboard's login writes. When that login lives on a remote environment, the gateway runs
operation() there through the helper's `provider-key` operation. That is why this module stays
free of aiohttp and of anything outside the helper bundle, and runs on Python 3.10.

Only resolve() returns a key. No error message, log line or operation result carries one.
"""
import json
import os
import urllib.error
import urllib.request

from devbox.secrets import keychain, vault_token
from devbox.store import providers

TIMEOUT = 10
# What a provider with key `none` (local Ollama) is sent: Claude Code wants a non-empty token.
NO_KEY = 'devbox-no-key'
MAX_KEY = 4096


class KeyRefError(RuntimeError):
    """A reference that didn't resolve. The message names the reference and the fix, never a key."""


class KeyMissing(KeyRefError):
    """The reference is fine, but nothing is stored there yet."""


class Bao:
    """One OpenBao or Vault server, as this home's token sees it."""

    def __init__(self, addr='', namespace='', label='OpenBao'):
        self.addr, self.namespace, self.label = addr.rstrip('/'), namespace, label
        self._entity = None

    def call(self, method, path, body=None):
        """(status, parsed JSON) for /v1/PATH. 4xx and 5xx are returned; no login or no server is a KeyRefError."""
        if not self.addr:
            raise KeyRefError('%s is not configured: set the [secrets] address in Settings' % self.label)
        token = vault_token.read_token()
        if not token:
            raise KeyRefError('not logged in to %s: log in from the dashboard' % self.label)
        headers = {'X-Vault-Token': token, **({'X-Vault-Namespace': self.namespace} if self.namespace else {})}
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
                raise KeyRefError('the %s login has expired: log in again from the dashboard' % self.label)
            if status != 200:
                raise KeyRefError('%s token lookup failed (%s)' % (self.label, status))
            self._entity = str((body.get('data') or {}).get('entity_id') or '')
            if not self._entity:
                raise KeyRefError('this %s token has no identity entity (a root or orphan token); '
                                  'log in from the dashboard instead' % self.label)
        return self._entity

    def kv_path(self, path):
        """(mount, path below it) of a KV v2 secret, with {entity} filled in; asked the way the CLIs ask it."""
        if providers.ENTITY in path:
            path = path.replace(providers.ENTITY, self.entity())
        status, body = self.call('GET', 'sys/internal/ui/mounts/' + path)
        if status in (401, 403):
            raise KeyRefError('permission denied for %s: check your %s policy' % (path, self.label))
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
    mount, rest = bao.kv_path(path)
    status, body = bao.call('GET', '%sdata/%s' % (mount, rest))
    if status == 404:
        raise KeyMissing('nothing is stored at %s%s yet' % (mount, rest))
    if status in (401, 403):
        raise KeyRefError('permission denied reading %s%s: check your %s policy' % (mount, rest, bao.label))
    if status != 200:
        raise KeyRefError('reading %s%s failed (%s): %s' % (mount, rest, status, _errors(body)))
    value = ((body.get('data') or {}).get('data') or {}).get(field)
    if not isinstance(value, str) or not value:
        raise KeyMissing('%s%s has no %s field' % (mount, rest, field))
    return value


def check(refs, bao=None):
    """{ref: {'state': found | missing | none | error, 'detail': text}}, for the Settings badges. The keys stay here."""
    bao = bao or Bao()
    return {ref: _state(ref, bao) for ref in dict.fromkeys(refs)}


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


def write_personal(ident, key, bao=None):
    """Save KEY under the user's own path for provider IDENT and return the reference to it."""
    bao = bao or Bao()
    key = _pasted(key)
    ref = providers.personal_ref(ident)
    _, path, field = providers.parse_ref(ref)
    mount, rest = bao.kv_path(path)
    status, body = bao.call('POST', '%sdata/%s' % (mount, rest), {'data': {field: key}})
    if status not in (200, 204):
        raise KeyRefError('saving the key to %s%s failed (%s): %s' % (mount, rest, status, _errors(body) or 'check your %s policy' % bao.label))
    return ref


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


def operation(request):
    """The helper's `provider-key` operation, which the gateway also runs in-process when the login is its own:
    `check` the listed references, or `write` a pasted key to the personal path. A key never comes back."""
    bao = Bao(request.get('addr') or '', request.get('namespace') or '', request.get('label') or 'OpenBao')
    if request.get('action') == 'check':
        return {'keys': check(request['refs'], bao)}
    if request.get('action') == 'write':
        return {'ref': write_personal(request['provider'], request['key'], bao)}
    raise ValueError('Unknown provider-key action')
