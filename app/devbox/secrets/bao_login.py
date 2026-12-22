"""OpenBao or Vault OIDC login owned by devbox: the dashboard starts it, /oidc/callback finishes it.

The token never reaches the browser: it is written to ~/.vault-token (0600), the
file `bao` reads in every session, on the host the sessions run on (the gateway,
or a remote target through its helper), and the browser only sees a status.
"""
import asyncio
import os
import secrets
import time
from urllib.parse import parse_qs, urlsplit

import aiohttp

from devbox.secrets import secrets_config
from devbox.store import settings_registry
from devbox.secrets.auth_relay import CALLBACK_PATH, Expired, Unknown
from devbox.secrets.vault_token import read_token, summarize, write_token

TTL_SECONDS = 300
MAX_PENDING = 16
TIMEOUT = aiohttp.ClientTimeout(total=10)


class BaoError(Exception):
    """The secrets server refused or could not be reached. The message is safe to show."""


def from_env(env=None):
    """A BaoLogin from the [secrets] settings, or None when no address is set (feature off).

    A malformed value in an env var stops the gateway, as it always has; the registry alone would skip it."""
    env = os.environ if env is None else env
    _refuse_bad_env(env)
    addr = settings_registry.parse_url(secrets_config.addr(env))  # VAULT_ADDR comes in unchecked as a default
    if not addr:
        return None
    role = settings_registry.get('secrets.oidc_role', env)
    mount = settings_registry.get('secrets.oidc_mount', env).strip('/')
    return BaoLogin(addr, role, mount, namespace=secrets_config.namespace(env), label=secrets_config.label(env))


def _refuse_bad_env(env):
    """ValueError naming the variable when an env var or alias for the login holds a malformed value."""
    for key in ('secrets.addr', 'secrets.oidc_role', 'secrets.oidc_mount'):
        setting = settings_registry.BY_KEY[key]
        for name in (setting.env, *setting.aliases):
            raw = env.get(name, '').strip()
            if not raw:
                continue
            try:
                settings_registry.coerce(setting, raw)
            except ValueError as exc:
                raise ValueError(f'{name}: {exc}') from None


def _errors(body):
    """The server's error text, trimmed; it never contains the code or a token."""
    errors = body.get('errors') if isinstance(body, dict) else None
    text = '; '.join(str(e) for e in errors) if isinstance(errors, list) else ''
    return text[:300] or 'no error message'


class BaoLogin:
    def __init__(self, addr, role, mount, clock=time.monotonic, namespace='', label='OpenBao'):
        self.addr, self.role, self.mount = addr, role, mount
        self.namespace, self.label = namespace, label
        self.clock = clock
        self.pending = {}

    def _url(self, path):
        return f'{self.addr}/v1/{path}'

    async def _call(self, client, method, path, headers=None, **kwargs):
        headers = {**(headers or {}), **({'X-Vault-Namespace': self.namespace} if self.namespace else {})}
        try:
            async with client.request(method, self._url(path), timeout=TIMEOUT, headers=headers, **kwargs) as response:
                try:
                    body = await response.json(content_type=None)
                except ValueError:
                    body = None
                return response.status, body
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
            raise BaoError(f'{self.label} is unreachable ({type(exc).__name__})') from None

    async def start(self, client, redirect_uri):
        """Ask the server for an authorization URL and remember its state for TTL_SECONDS."""
        nonce = secrets.token_urlsafe(32)
        status, body = await self._call(client, 'POST', f'auth/{self.mount}/oidc/auth_url', json={
            'role': self.role, 'redirect_uri': redirect_uri, 'client_nonce': nonce})
        if status != 200:
            raise BaoError(f'{self.label} refused the login ({status}: {_errors(body)})')
        url = ((body or {}).get('data') or {}).get('auth_url') or ''
        # OpenBao and Vault answer an unregistered redirect_uri with an empty auth_url, not an error.
        if not url:
            raise BaoError(f'{self.label} returned no sign-in URL; is {redirect_uri} an allowed redirect URI of role {self.role}?')
        state = (parse_qs(urlsplit(url).query).get('state') or [''])[0]
        if not state:
            raise BaoError(f'{self.label} returned a sign-in URL without a state')
        self._purge()
        while len(self.pending) >= MAX_PENDING:
            self.pending.pop(next(iter(self.pending)))
        self.pending[state] = {'nonce': nonce, 'expires': self.clock() + TTL_SECONDS}
        return url

    def owns(self, state):
        return bool(state) and state in self.pending

    def claim(self, state):
        """Single use: the entry is removed whether or not it has expired. Returns the client nonce."""
        entry = self.pending.pop(state, None) if state else None
        if entry is None:
            raise Unknown()
        if self.clock() >= entry['expires']:
            raise Expired()
        return entry['nonce']

    async def finish(self, client, state, nonce, query, store=None):
        """Exchange the callback with the server and store the token. Returns its TTL in seconds.

        STORE is an async callable taking the token; the default writes the local ~/.vault-token."""
        params = {'state': state, 'client_nonce': nonce}
        for key in ('code', 'error', 'error_description'):
            if query.get(key):
                params[key] = query[key]
        status, body = await self._call(client, 'GET', f'auth/{self.mount}/oidc/callback', params=params)
        auth = (body or {}).get('auth') if isinstance(body, dict) else None
        token = auth.get('client_token') if isinstance(auth, dict) else None
        if status != 200 or not isinstance(token, str) or not token:
            raise BaoError(f'{self.label} rejected the login ({status}: {_errors(body)})')
        if store is None:
            await asyncio.to_thread(write_token, token)
        else:
            await store(token)
        return auth.get('lease_duration')

    async def status(self, client):
        """Who ~/.vault-token belongs to and how long it lasts. Never includes the token."""
        token = await asyncio.to_thread(read_token)
        if not token:
            return {'enabled': True, 'logged_in': False}
        status, body = await self._call(client, 'GET', 'auth/token/lookup-self', headers={'X-Vault-Token': token})
        try:
            return summarize(status, body, self.label)
        except ValueError as exc:
            raise BaoError(str(exc)) from None

    def _purge(self):
        # Expired entries linger one more TTL so a late click reports "expired", not "unknown".
        now = self.clock()
        self.pending = {s: e for s, e in self.pending.items() if e['expires'] + TTL_SECONDS > now}


def redirect_uri(base):
    return f'{base}{CALLBACK_PATH}'
