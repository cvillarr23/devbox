"""The GitHub CLI's login on the host this runs on: its status, a token handed in, and logout.

Free of asyncio and aiohttp so the helper bundle can use it on Python 3.10: the gateway's own login
(gh_login) shares the parsing, and a remote target's helper runs the `gh-token` operation with it.
"""
import json
import os
import subprocess

HOST = 'github.com'
ENV_TOKENS = ('GH_TOKEN', 'GITHUB_TOKEN')
TIMEOUT = 20


def env_token(env=None):
    """The name of the environment variable gh takes its token from, or ''."""
    env = os.environ if env is None else env
    return next((name for name in ENV_TOKENS if env.get(name, '').strip()), '')


def trim(text):
    """The last lines of gh's output, short enough to show."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return ' '.join(lines[-3:])[-300:] or 'no output'


def accounts(status_json):
    """The github.com accounts in `gh auth status --json hosts` output."""
    try:
        hosts = json.loads(status_json).get('hosts') or {}
    except (ValueError, AttributeError):
        raise ValueError('gh auth status returned no JSON') from None
    return [a for a in hosts.get(HOST) or [] if isinstance(a, dict)]


def summary(accounts_, token_var):
    """The status the dashboard shows for gh's active github.com account. Never includes the token."""
    account = next((a for a in accounts_ if a.get('active')), None)
    if account is None:
        return {'host': HOST, 'logged_in': False, 'env_token': token_var}
    out = {'host': HOST, 'logged_in': account.get('state') == 'success', 'user': str(account.get('login') or ''),
           'scopes': str(account.get('scopes') or ''), 'token_source': str(account.get('tokenSource') or ''),
           'env_token': token_var}
    if not out['logged_in']:
        out['error'] = 'The GitHub token of %s no longer works; log in again.' % (out['user'] or HOST)
    return out


def _gh(args, data=None):
    """gh's stdout (blocking); ValueError with its stderr when it fails."""
    try:
        done = subprocess.run(['gh', *args], input=data or '', capture_output=True, text=True, timeout=TIMEOUT)
    except FileNotFoundError:
        raise ValueError('gh is not installed on the target') from None
    except subprocess.TimeoutExpired:
        raise ValueError('gh %s timed out' % args[0]) from None
    if done.returncode:
        raise ValueError(trim(done.stderr))
    return done.stdout


def status():
    return summary(accounts(_gh(['auth', 'status', '--hostname', HOST, '--json', 'hosts'])), env_token())


def write(token):
    """Store TOKEN as gh's github.com login, as `gh auth login --with-token` does, and let git push with it."""
    _gh(['auth', 'login', '--with-token', '--hostname', HOST, '--git-protocol', 'https'], data=token + '\n')
    _gh(['auth', 'setup-git', '--hostname', HOST])


def logout():
    for account in accounts(_gh(['auth', 'status', '--hostname', HOST, '--json', 'hosts'])):
        _gh(['auth', 'logout', '--hostname', HOST, '--user', str(account.get('login') or '')])
