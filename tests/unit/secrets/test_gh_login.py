"""Dashboard GitHub login: the gateway drives `gh auth login --web` against a fake gh in a temporary GH_CONFIG_DIR."""
import asyncio
import json
import os
import sys
from pathlib import Path

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.secrets import gh_login
from devbox.runtime import runtime
from devbox.gateway import server

CODE = 'AB12-CD34'
TOKEN = 'gho_SECRET-github-token-value'
ACCOUNT = {'state': 'success', 'active': True, 'host': 'github.com', 'login': 'octo', 'tokenSource': 'hosts.yml',
           'scopes': 'gist, read:org, repo, workflow', 'gitProtocol': 'https'}

# Plays gh 2.105's non-TTY device login: prints the code and URL, then "polls" until the test writes
# the outcome to GH_CONFIG_DIR/approve. Accounts live in hosts.json; the token only in hosts.yml.
FAKE_GH = r'''
import json, os, sys, time, pathlib
d = pathlib.Path(os.environ['GH_CONFIG_DIR'])
args = sys.argv[1:]
with open(d / 'calls.log', 'a') as f:
    f.write(json.dumps({'args': args, 'browser': os.environ.get('GH_BROWSER')}) + '\n')
hosts = d / 'hosts.json'
accounts = json.loads(hosts.read_text()) if hosts.exists() else []
if args[:2] == ['auth', 'status']:
    print(json.dumps({'hosts': {'github.com': accounts} if accounts else {}}))
    sys.exit(0)
if args[:2] == ['auth', 'logout']:
    user = args[args.index('--user') + 1]
    hosts.write_text(json.dumps([a for a in accounts if a['login'] != user]))
    sys.exit(0)
mode = os.environ.get('FAKE_GH_MODE', 'code')
if mode == 'broken':
    print('error: connecting to github.com: no route to host', file=sys.stderr)
    sys.exit(1)
if mode == 'silent':
    time.sleep(30)
(d / 'login.pid').write_text(str(os.getpid()))
sys.stderr.write('\n! One-time code (%s) copied to clipboard\n' % os.environ['FAKE_GH_CODE'])
sys.stderr.write('Open this URL to continue in your web browser: https://github.com/login/device\n')
sys.stderr.flush()
approve = d / 'approve'
while not approve.exists():
    time.sleep(0.02)
outcome = approve.read_text()
if outcome == 'success':
    (d / 'hosts.yml').write_text('github.com:\n  oauth_token: %s\n' % os.environ['FAKE_GH_TOKEN'])
    hosts.write_text(json.dumps([json.loads(os.environ['FAKE_GH_ACCOUNT'])]))
    print('Logged in as octo', file=sys.stderr)
    sys.exit(0)
if outcome == 'expired':
    print('error: failed to authenticate via web browser: expired_token', file=sys.stderr)
elif outcome == 'denied':
    print('error: failed to authenticate via web browser: access_denied', file=sys.stderr)
else:
    print('error: ' + outcome, file=sys.stderr)
sys.exit(1)
'''


@pytest.fixture
def gh(tmp_path, monkeypatch):
    """The temporary GH_CONFIG_DIR, with a fake `gh` first on PATH."""
    bin_dir, config = tmp_path / 'bin', tmp_path / 'gh-config'
    bin_dir.mkdir()
    config.mkdir()
    script = bin_dir / 'gh'
    script.write_text('#!%s\n%s' % (sys.executable, FAKE_GH))
    script.chmod(0o755)
    for name in gh_login.ENV_TOKENS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('PATH', '%s%s%s' % (bin_dir, os.pathsep, os.environ['PATH']))
    monkeypatch.setenv('GH_CONFIG_DIR', str(config))
    monkeypatch.setenv('FAKE_GH_CODE', CODE)
    monkeypatch.setenv('FAKE_GH_TOKEN', TOKEN)
    monkeypatch.setenv('FAKE_GH_ACCOUNT', json.dumps(ACCOUNT))
    return config


def calls(config):
    lines = (config / 'calls.log').read_text().splitlines() if (config / 'calls.log').exists() else []
    return [json.loads(line) for line in lines]


def logins(config):
    return [c['args'] for c in calls(config) if c['args'][:2] == ['auth', 'login']]


def alive(config):
    try:
        os.kill(int((config / 'login.pid').read_text()), 0)
    except ProcessLookupError:
        return False
    return True


async def finish(login, config, outcome):
    (config / 'approve').write_text(outcome)
    await asyncio.wait_for(login._task, 5)


@pytest.mark.asyncio
async def test_start_parses_code_and_url_and_keeps_gh_off_the_gateways_browser(gh):
    login = gh_login.GhLogin()
    progress = await login.start()
    assert progress['state'] == 'pending'
    assert progress['user_code'] == CODE
    assert progress['verification_uri'] == 'https://github.com/login/device'
    assert 0 < progress['expires_in'] <= gh_login.TTL_SECONDS
    [call] = [c for c in calls(gh) if c['args'][:2] == ['auth', 'login']]
    assert call['args'] == ['auth', 'login', '--web', '--hostname', 'github.com', '--git-protocol', 'https',
                            '--scopes', 'workflow', '--skip-ssh-key', '--clipboard=false']
    assert call['browser'] == 'true'
    await login.close()


@pytest.mark.asyncio
async def test_success_logs_gh_in_and_status_names_the_user(gh, capsys):
    login = gh_login.GhLogin()
    await login.start()
    await finish(login, gh, 'success')
    status = await login.status()
    assert status['logged_in'] is True
    assert status['user'] == 'octo'
    assert status['scopes'] == 'gist, read:org, repo, workflow'
    assert status['login'] == {'state': 'done'}
    assert TOKEN not in json.dumps(status)
    out = capsys.readouterr().out
    assert 'github-login outcome=done' in out
    assert CODE not in out and TOKEN not in out


@pytest.mark.asyncio
@pytest.mark.parametrize('outcome, state', [('expired', 'expired'), ('denied', 'denied')])
async def test_expired_and_denied_codes_are_reported(gh, outcome, state):
    login = gh_login.GhLogin()
    await login.start()
    await finish(login, gh, outcome)
    assert login.progress() == {'state': state}
    assert (await login.status())['logged_in'] is False


@pytest.mark.asyncio
async def test_other_failures_carry_ghs_reason(gh):
    login = gh_login.GhLogin()
    await login.start()
    await finish(login, gh, 'HTTP 502 from github.com')
    assert login.progress() == {'state': 'failed', 'error': 'error: HTTP 502 from github.com'}


@pytest.mark.asyncio
async def test_a_long_wait_for_approval_still_succeeds(gh):
    """gh polls at GitHub's interval and backs off on slow_down itself; the gateway only waits for it."""
    login = gh_login.GhLogin()
    await login.start()
    await asyncio.sleep(0.5)
    assert login.progress()['state'] == 'pending'
    await finish(login, gh, 'success')
    assert login.progress() == {'state': 'done'}


@pytest.mark.asyncio
async def test_concurrent_starts_share_one_gh_login(gh):
    login = gh_login.GhLogin()
    first, second = await asyncio.gather(login.start(), login.start())
    assert first['user_code'] == second['user_code'] == CODE
    assert len(logins(gh)) == 1
    await login.close()


@pytest.mark.asyncio
async def test_gh_is_killed_when_the_code_expires(gh):
    login = gh_login.GhLogin(ttl=0.3)
    await login.start()
    await asyncio.wait_for(login._task, 5)
    assert login.progress() == {'state': 'expired'}
    assert not alive(gh)


@pytest.mark.asyncio
async def test_close_kills_a_pending_login(gh):
    login = gh_login.GhLogin()
    await login.start()
    await login.close()
    assert login.progress() == {'state': 'cancelled'}
    assert not alive(gh)


@pytest.mark.asyncio
async def test_start_fails_with_ghs_error_when_no_code_is_printed(gh, monkeypatch):
    monkeypatch.setenv('FAKE_GH_MODE', 'broken')
    with pytest.raises(gh_login.GhError, match='no route to host'):
        await gh_login.GhLogin().start()


@pytest.mark.asyncio
async def test_start_gives_up_on_a_silent_gh(gh, monkeypatch):
    monkeypatch.setenv('FAKE_GH_MODE', 'silent')
    login = gh_login.GhLogin(code_wait=0.3)
    with pytest.raises(gh_login.GhError, match='no one-time code'):
        await login.start()
    assert login.progress() == {'state': 'idle'}


@pytest.mark.asyncio
async def test_missing_gh_is_named(gh):
    with pytest.raises(gh_login.GhError, match='gh is not installed on the gateway'):
        await gh_login.GhLogin(gh=str(gh / 'no-such-gh')).status()


@pytest.mark.asyncio
async def test_a_token_that_stopped_working_shows_as_logged_out(gh):
    (gh / 'hosts.json').write_text(json.dumps([{**ACCOUNT, 'state': 'error'}]))
    status = await gh_login.GhLogin().status()
    assert status['logged_in'] is False
    assert 'log in again' in status['error']


@pytest.mark.asyncio
async def test_logout_removes_every_github_account(gh):
    (gh / 'hosts.json').write_text(json.dumps([ACCOUNT, {**ACCOUNT, 'login': 'other', 'active': False}]))
    status = await gh_login.GhLogin().logout()
    assert status['logged_in'] is False
    assert [c['args'] for c in calls(gh) if c['args'][:2] == ['auth', 'logout']] == [
        ['auth', 'logout', '--hostname', 'github.com', '--user', 'octo'],
        ['auth', 'logout', '--hostname', 'github.com', '--user', 'other']]


@pytest.mark.asyncio
async def test_env_token_refuses_login_and_logout(gh, monkeypatch):
    monkeypatch.setenv('GH_TOKEN', TOKEN)
    login = gh_login.GhLogin()
    with pytest.raises(gh_login.EnvTokenSet, match='GH_TOKEN is set'):
        await login.start()
    with pytest.raises(gh_login.EnvTokenSet):
        await login.logout()
    assert logins(gh) == []
    assert (await login.status())['env_token'] == 'GH_TOKEN'


def gateway(tmp_path, monkeypatch):
    """A test client for a gateway whose state, sockets and HOME are all under TMP_PATH."""
    for key in [k for k in os.environ if k.startswith('DEVBOX_')]:
        monkeypatch.delenv(key)
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    monkeypatch.setenv('DEVBOX_SOCKET', str(tmp_path / 'ctl.sock'))
    (tmp_path / 'home').mkdir()
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    rt = runtime.Runtime()
    rt.ensure = AsyncMock(side_effect=AssertionError('must not start a terminal'))
    app = server.create_app(rt)
    return TestClient(TestServer(app), headers={'Authorization': 'Bearer ' + app['token']}), app


@pytest_asyncio.fixture
async def devbox(tmp_path, monkeypatch, gh):
    client, app = gateway(tmp_path, monkeypatch)
    async with client:
        client.origin = f'http://{client.host}:{client.port}'
        yield client, app


def post(client, path):
    return client.post(path, json={}, headers={'Origin': client.origin})


@pytest.mark.asyncio
async def test_routes_log_in_and_out_without_showing_the_token(devbox, gh):
    client, app = devbox
    response = await post(client, '/api/github/login')
    assert response.status == 200
    assert response.headers['Cache-Control'] == 'no-store'
    assert (await response.json())['user_code'] == CODE
    assert (await (await client.get('/api/github')).json())['login']['state'] == 'pending'
    await finish(app['github'], gh, 'success')
    status = await client.get('/api/github')
    text = await status.text()
    assert json.loads(text)['user'] == 'octo'
    assert TOKEN not in text
    out = await post(client, '/api/github/logout')
    assert (await out.json())['logged_in'] is False


@pytest.mark.asyncio
async def test_routes_refuse_with_env_token(devbox, monkeypatch):
    client, _ = devbox
    monkeypatch.setenv('GITHUB_TOKEN', TOKEN)
    for path in ('/api/github/login', '/api/github/logout'):
        response = await post(client, path)
        assert response.status == 409
        assert 'GITHUB_TOKEN is set' in (await response.json())['error']
    assert TOKEN not in await (await client.get('/api/github')).text()


@pytest.mark.asyncio
async def test_login_route_needs_the_dashboards_origin(devbox, gh):
    client, _ = devbox
    response = await client.post('/api/github/login', json={})
    assert response.status == 403
    assert logins(gh) == []


@pytest.mark.asyncio
async def test_gateway_shutdown_kills_a_pending_login(tmp_path, monkeypatch, gh):
    client, _ = gateway(tmp_path, monkeypatch)
    async with client:
        client.origin = f'http://{client.host}:{client.port}'
        assert (await post(client, '/api/github/login')).status == 200
    assert not alive(gh)
