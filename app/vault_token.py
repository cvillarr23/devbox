"""The OpenBao or Vault token file (~/.vault-token) and its lookup, free of aiohttp so the helper bundle can use it."""
import json
import os
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

LOOKUP_TIMEOUT = 10


def token_path():
    return Path.home() / '.vault-token'


def write_token(token):
    """Atomically replace ~/.vault-token, never readable by anyone but the owner."""
    path = token_path()
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.vault-token.')
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w') as f:
            f.write(token)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def read_token():
    try:
        return token_path().read_text().strip()
    except FileNotFoundError:
        return ''


def summarize(status, body, label='OpenBao'):
    """The status shape the dashboard shows, from a lookup-self answer. Never includes the token."""
    if status in (401, 403):
        return {'enabled': True, 'logged_in': False}
    if status != 200:
        raise ValueError(f'{label} token lookup failed ({status})')
    data = (body or {}).get('data') or {}
    ttl = data.get('ttl')
    return {'enabled': True, 'logged_in': True,
            'expires_in': ttl if isinstance(ttl, int) and ttl > 0 else None,
            'display_name': str(data.get('display_name') or '')[:120]}


def status(addr, namespace='', label='OpenBao'):
    """Look this home's token up at the server (blocking). The token never leaves this process."""
    token = read_token()
    if not token:
        return {'enabled': True, 'logged_in': False}
    headers = {'X-Vault-Token': token, **({'X-Vault-Namespace': namespace} if namespace else {})}
    request = urllib.request.Request(f'{addr}/v1/auth/token/lookup-self', headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=LOOKUP_TIMEOUT) as response:
            code, body = response.status, json.load(response)
    except urllib.error.HTTPError as exc:
        code, body = exc.code, None
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise ValueError(f'{label} is unreachable from the target ({type(exc).__name__})') from None
    return summarize(code, body, label)
