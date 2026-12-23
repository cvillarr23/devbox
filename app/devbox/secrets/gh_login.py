"""The gateway's GitHub login: the dashboard drives `gh auth login --web` and gh stores the token itself.

gh's own device flow needs no callback URL and no OAuth app of devbox's. gh keeps the token where it
always does (the keychain on a Mac, hosts.yml under the persistent HOME in the image) and refreshes an
expiring one. The browser only sees the one-time code, the verification URL and a status; the code is
useless without the user's own GitHub session.
"""
import asyncio
import os
import re
import time

from devbox.secrets.gh_token import ENV_TOKENS, HOST, accounts, env_token, summary, trim

EXTRA_SCOPES = 'workflow'  # gh adds its defaults: repo, read:org and gist
TTL_SECONDS = 900  # GitHub's device codes last 15 minutes
CODE_WAIT = 15
RUN_TIMEOUT = 20
CODE = re.compile(r'\b([A-Z0-9]{4}-[A-Z0-9]{4})\b')
VERIFY_URL = re.compile(r'https://\S+/login/device\S*')
# Keep gh from opening a browser on the gateway (the image's BROWSER opens one in the dashboard),
# touching its clipboard or prompting.
LOGIN_ENV = {'GH_BROWSER': 'true', 'BROWSER': 'true', 'GH_PROMPT_DISABLED': '1', 'GH_NO_UPDATE_NOTIFIER': '1'}


class GhError(Exception):
    """gh failed or is missing. The message is safe to show."""


class EnvTokenSet(GhError):
    """A token in the gateway's environment wins over any stored login, so logging in or out would do nothing."""


def _outcome(returncode, output):
    """The finished login's state and, for a failure, gh's reason."""
    if returncode == 0:
        return 'done', ''
    lower = output.lower()
    if 'expired' in lower:
        return 'expired', ''
    if 'denied' in lower:
        return 'denied', ''
    return 'failed', trim(output)


class GhLogin:
    def __init__(self, gh='gh', clock=time.monotonic, ttl=TTL_SECONDS, code_wait=CODE_WAIT, on_login=None):
        """ON_LOGIN, when given, is awaited after a login succeeds; the dict it returns joins the outcome."""
        self.gh, self.clock, self.ttl, self.code_wait, self.on_login = gh, clock, ttl, code_wait, on_login
        self.flow = None
        self._proc = None
        self._task = None
        self._lock = asyncio.Lock()

    async def _run(self, args, timeout=RUN_TIMEOUT):
        """gh's stdout for ARGS; GhError with its stderr when it fails."""
        proc = await self._spawn(args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout)
        except asyncio.TimeoutError:
            await _kill(proc)
            raise GhError('gh %s timed out' % args[0]) from None
        if proc.returncode:
            raise GhError(trim(err.decode(errors='replace')))
        return out.decode(errors='replace')

    async def _spawn(self, args, **pipes):
        try:
            return await asyncio.create_subprocess_exec(self.gh, *args, stdin=asyncio.subprocess.DEVNULL,
                                                        env={**os.environ, **LOGIN_ENV}, **pipes)
        except FileNotFoundError:
            raise GhError('gh is not installed on the gateway') from None

    async def _accounts(self):
        out = await self._run(['auth', 'status', '--hostname', HOST, '--json', 'hosts'])
        try:
            return accounts(out)
        except ValueError as exc:
            raise GhError(str(exc)) from None

    async def status(self):
        """Who gh is logged in as on github.com, plus the login in progress."""
        return {**summary(await self._accounts(), env_token()), 'login': self.progress()}

    async def token(self):
        """gh's github.com token, to hand to a remote target's helper. Never shown or logged."""
        return (await self._run(['auth', 'token', '--hostname', HOST])).strip()

    async def start(self):
        """Start gh's device login, or return the one already waiting. Returns progress()."""
        _refuse_env_token()
        async with self._lock:
            if self._pending():
                return self.progress()
            proc = await self._spawn(['auth', 'login', '--web', '--hostname', HOST, '--git-protocol', 'https',
                                      '--scopes', EXTRA_SCOPES, '--skip-ssh-key', '--clipboard=false'],
                                     stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
            try:
                code, url = await asyncio.wait_for(_read_code(proc), self.code_wait)
            except asyncio.TimeoutError:
                await _kill(proc)
                raise GhError('gh printed no one-time code within %ds' % self.code_wait) from None
            except GhError:
                await _kill(proc)
                raise
            self.flow = {'state': 'pending', 'user_code': code, 'verification_uri': url,
                         'expires': self.clock() + self.ttl}
            self._proc = proc
            self._task = asyncio.create_task(self._finish(proc))
            return self.progress()

    async def _finish(self, proc):
        """Wait for gh to finish polling GitHub and record how the login ended, from what it printed after the code."""
        try:
            rest = await asyncio.wait_for(proc.stdout.read(), max(0, self.flow['expires'] - self.clock()))
            await proc.wait()
            state, error = _outcome(proc.returncode, rest.decode(errors='replace'))
        except asyncio.TimeoutError:
            await _kill(proc)
            state, error = 'expired', ''
        self._proc = None
        delivered = await self.on_login() if state == 'done' and self.on_login else {}
        self.flow = {'state': state, **({'error': error} if error else {}), **delivered}
        print('github-login outcome=%s' % state, flush=True)

    def _pending(self):
        return self.flow is not None and self.flow['state'] == 'pending'

    def progress(self):
        """The login in progress or the last one's outcome: idle, pending, done, expired, denied, failed or cancelled."""
        if self.flow is None:
            return {'state': 'idle'}
        if not self._pending():
            return dict(self.flow)
        return {'state': 'pending', 'user_code': self.flow['user_code'], 'verification_uri': self.flow['verification_uri'],
                'expires_in': max(0, int(self.flow['expires'] - self.clock()))}

    async def logout(self):
        """Stop any pending login and remove every stored github.com account from gh. Returns status()."""
        _refuse_env_token()
        async with self._lock:
            await self.close()
            self.flow = None
            for account in await self._accounts():
                await self._run(['auth', 'logout', '--hostname', HOST, '--user', str(account.get('login') or '')])
        return await self.status()

    async def close(self):
        """Kill a pending login's gh, as on gateway shutdown."""
        proc, task = self._proc, self._task
        if proc is None:
            return
        await _kill(proc)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.flow, self._proc, self._task = {'state': 'cancelled'}, None, None


def _refuse_env_token():
    name = env_token()
    if name:
        raise EnvTokenSet('%s is set in the gateway\'s environment and wins over a stored login; '
                          'change it where it is set' % name)


async def _read_code(proc):
    """Read gh's output until it has shown the one-time code and the URL. Returns (code, url)."""
    seen, code, url = '', None, None
    while code is None or url is None:
        line = (await proc.stdout.readline()).decode(errors='replace')
        if not line:
            await proc.wait()
            raise GhError('gh login did not start: %s' % trim(seen))
        seen += line
        code = code or _match(CODE, line, 1)
        url = url or _match(VERIFY_URL, line, 0)
    return code, url


def _match(pattern, line, group):
    match = pattern.search(line)
    return match.group(group) if match else None


async def _kill(proc):
    if proc.returncode is None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
    await proc.wait()
