"""Dashboard GitHub login: the gateway drives `gh auth login --web` against a fake gh in a temporary GH_CONFIG_DIR."""
import asyncio
import json
import os
import sys
import threading
from pathlib import Path

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.ci import github_health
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
    (d / 'hosts.yml').unlink(missing_ok=True)
    sys.exit(0)
if args[:2] == ['auth', 'token']:
    if not (d / 'hosts.yml').exists():
        print('no oauth token found for github.com', file=sys.stderr)
        sys.exit(1)
    print((d / 'hosts.yml').read_text().split('oauth_token: ')[1].strip())
    sys.exit(0)
if args[:2] == ['auth', 'setup-git']:
    sys.exit(0)
if '--with-token' in args:
    (d / 'hosts.yml').write_text('github.com:\n  oauth_token: %s\n' % sys.stdin.read().strip())
    hosts.write_text(json.dumps([json.loads(os.environ['FAKE_GH_ACCOUNT'])]))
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


def token_requests(helper):
    return [r for r in helper.requests if r.get('operation') == 'gh-token']


def alive(config):
    try:
        os.kill(int((config / 'login.pid').read_text()), 0)
    except ProcessLookupError:
        return False
    return True


async def finish(login, config, outcome):
    pending = config / 'approve.tmp'
    pending.write_text(outcome)
    pending.replace(config / 'approve')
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
async def test_a_login_clears_the_watchers_failed_reads_so_wait_ci_takes_waits_again(devbox, gh):
    client, app = devbox
    github_health.note('api', RuntimeError('To get started with GitHub CLI, please run:  gh auth login'))
    assert (await (await client.get('/api/github')).json())['watcher']['reason'] == 'not logged in'
    await post(client, '/api/github/login')
    await finish(app['github'], gh, 'success')
    assert github_health.blocked() is None
    assert (await (await client.get('/api/github')).json())['watcher'] is None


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


class WorkersHelper:
    """A connected remote session's helper: the real rpc, run with the workers pod's own gh config."""

    # GH_CONFIG_DIR is process-wide, so two helpers must not swap it at once.
    env_lock = threading.Lock()

    def __init__(self, config, features=None):
        from devbox.install import release
        self.config, self.requests = config, []
        self.features = frozenset(release.FEATURES if features is None else features)

    def _rpc(self, request):
        from devbox.remote import remote
        if request.get('operation') != 'gh-token':
            return remote.rpc(request)
        with self.env_lock:
            old = os.environ['GH_CONFIG_DIR']
            os.environ['GH_CONFIG_DIR'] = str(self.config)
            try:
                return remote.rpc(request)
            finally:
                os.environ['GH_CONFIG_DIR'] = old

    async def call(self, request, timeout=15):
        self.requests.append(request)
        return await asyncio.to_thread(self._rpc, request)

    async def close(self):
        pass


@pytest.fixture
def workers(devbox, tmp_path):
    """The two-pod layout: sessions run in a remote environment whose gh config is not the gateway's."""
    client, app = devbox
    rt = app['runtime']
    rt.targets = {'workers': {'type': 'kubernetes'}}
    rt.default_environment = 'workers'
    rt.sessions['child'] = {'name': 'child', 'environment': 'workers', 'connection': 'connected',
                            'target': {'type': 'kubernetes'}}
    config = tmp_path / 'workers-gh'
    config.mkdir()
    helper = WorkersHelper(config)
    rt.remotes['child'] = helper
    return client, app, config, helper


@pytest.mark.asyncio
async def test_a_login_is_delivered_to_the_target_sessions_run_on(workers, gh, capsys):
    client, app, workers_gh, helper = workers
    await post(client, '/api/github/login')
    await finish(app['github'], gh, 'success')
    assert app['github'].progress() == {'state': 'done', 'target': 'workers'}
    assert TOKEN in (workers_gh / 'hosts.yml').read_text()
    assert [c['args'][:2] for c in calls(workers_gh)] == [['auth', 'login'], ['auth', 'setup-git']]
    text = await (await client.get('/api/github')).text()
    assert json.loads(text)['target'] == {'environment': 'workers', 'host': 'github.com', 'logged_in': True, 'user': 'octo',
                                          'scopes': ACCOUNT['scopes'], 'token_source': 'hosts.yml', 'env_token': ''}
    assert TOKEN not in text and TOKEN not in capsys.readouterr().out
    assert TOKEN not in json.dumps([r for r in helper.requests if r.get('action') != 'write'])


@pytest.mark.asyncio
async def test_a_failed_delivery_keeps_the_gateway_login_and_can_be_retried(workers, gh):
    client, app, workers_gh, helper = workers
    helper.features = frozenset({'prompts'})
    await post(client, '/api/github/login')
    await finish(app['github'], gh, 'success')
    progress = app['github'].progress()
    assert progress['state'] == 'done' and 'update the target helper' in progress['target_error']
    status = await (await client.get('/api/github')).json()
    assert status['logged_in'] is True and 'update the target helper' in status['target']['error']
    assert (await post(client, '/api/github/push')).status == 502
    helper.features = frozenset(helper.features | {'gh-token'})
    pushed = await post(client, '/api/github/push')
    assert pushed.status == 200 and (await pushed.json())['target']['logged_in'] is True
    assert TOKEN in (workers_gh / 'hosts.yml').read_text()


@pytest.mark.asyncio
async def test_logout_clears_the_gateway_first_then_the_target(workers, gh):
    client, app, workers_gh, helper = workers
    await post(client, '/api/github/login')
    await finish(app['github'], gh, 'success')
    status = await (await post(client, '/api/github/logout')).json()
    assert status['logged_in'] is False and status['target']['logged_in'] is False
    assert not (gh / 'hosts.yml').exists() and not (workers_gh / 'hosts.yml').exists()


@pytest.mark.asyncio
async def test_a_target_that_cannot_log_out_is_named_and_the_gateway_stays_logged_out(workers, gh):
    client, app, workers_gh, helper = workers
    await post(client, '/api/github/login')
    await finish(app['github'], gh, 'success')
    helper.features = frozenset({'prompts'})
    response = await post(client, '/api/github/logout')
    status = await response.json()
    assert response.status == 200 and status['logged_in'] is False
    assert status['target']['error'].startswith('Still logged in on workers')
    assert not (gh / 'hosts.yml').exists()


@pytest.fixture
def builder(workers, tmp_path):
    """A second remote environment, not the default, with its own gh config and a connected session."""
    client, app, _, _ = workers
    rt = app['runtime']
    rt.targets.update({'builder': {'type': 'ssh'}, 'local': {'type': 'local'}})
    rt.sessions['other'] = {'name': 'other', 'environment': 'builder', 'connection': 'connected',
                            'target': {'type': 'ssh'}}
    config = tmp_path / 'builder-gh'
    config.mkdir()
    helper = WorkersHelper(config)
    rt.remotes['other'] = helper
    return client, app, config, helper


async def log_in(client, app, gh):
    await post(client, '/api/github/login')
    await finish(app['github'], gh, 'success')


async def background_meta(rt):
    """Mirror a meta change the way Runtime.poll does, so it lands in the helper's request log."""
    from devbox.store import devbox_store as store
    store.update_meta('other', {'title': 'background poll'})
    await rt.sync_meta('other')


def send(client, environment):
    return client.post('/api/github/push', json={'environment': environment}, headers={'Origin': client.origin})


async def others(client):
    return (await (await client.get('/api/github')).json())['others']


@pytest.mark.asyncio
async def test_a_login_reaches_another_environment_only_once_the_user_sends_it(builder, gh):
    client, app, builder_gh, helper = builder
    await log_in(client, app, gh)
    await background_meta(app['runtime'])
    assert await others(client) == [{'environment': 'builder', 'sent': False}]
    assert token_requests(helper) == []
    response = await send(client, 'builder')
    assert response.status == 200
    assert (await response.json())['others'] == [{'environment': 'builder', 'sent': True}]
    assert TOKEN in (builder_gh / 'hosts.yml').read_text()


@pytest.mark.asyncio
@pytest.mark.parametrize('environment', ['nowhere', 'local'])
async def test_the_login_is_not_sent_to_an_unknown_or_local_environment(builder, gh, environment):
    client, app, _, _ = builder
    await log_in(client, app, gh)
    assert (await send(client, environment)).status == 404


@pytest.mark.asyncio
async def test_a_new_login_is_delivered_again_to_sent_environments(builder, gh):
    client, app, builder_gh, _ = builder
    await log_in(client, app, gh)
    await send(client, 'builder')
    (builder_gh / 'hosts.yml').unlink()
    (gh / 'approve').unlink()
    await log_in(client, app, gh)
    assert TOKEN in (builder_gh / 'hosts.yml').read_text()


@pytest.mark.asyncio
async def test_a_new_login_names_the_sent_environments_it_did_not_reach(builder, gh):
    client, app, _, helper = builder
    await log_in(client, app, gh)
    await send(client, 'builder')
    helper.features = frozenset({'prompts'})
    (gh / 'approve').unlink()
    await log_in(client, app, gh)
    progress = app['github'].progress()
    assert progress['target'] == 'workers' and 'target_error' not in progress
    assert 'update the target helper' in progress['other_errors']['builder']


@pytest.mark.asyncio
async def test_logout_reaches_every_environment_that_got_the_login(builder, gh):
    client, app, builder_gh, helper = builder
    await log_in(client, app, gh)
    await send(client, 'builder')
    status = await (await post(client, '/api/github/logout')).json()
    assert not (builder_gh / 'hosts.yml').exists()
    assert status['others'] == [{'environment': 'builder', 'sent': False}] and 'other_errors' not in status


@pytest.mark.asyncio
async def test_a_sent_environment_that_cannot_log_out_is_named_and_stays_remembered(builder, gh):
    client, app, _, helper = builder
    await log_in(client, app, gh)
    await send(client, 'builder')
    helper.features = frozenset({'prompts'})
    status = await (await post(client, '/api/github/logout')).json()
    assert status['other_errors']['builder'].startswith('Still logged in on builder')
    assert status['others'] == [{'environment': 'builder', 'sent': True}]
    assert status['target']['logged_in'] is False


@pytest.mark.asyncio
async def test_a_former_default_environment_is_still_logged_out(builder, gh):
    client, app, _, _ = builder
    await log_in(client, app, gh)
    app['runtime'].default_environment = 'builder'
    workers_gh = app['runtime'].remotes['child'].config
    await post(client, '/api/github/logout')
    assert not (workers_gh / 'hosts.yml').exists()


@pytest.mark.asyncio
async def test_a_send_a_helper_refuses_is_not_remembered(builder, gh):
    client, app, _, helper = builder
    helper.features = frozenset({'prompts'})
    await log_in(client, app, gh)
    response = await send(client, 'builder')
    assert response.status == 502 and 'builder' in (await response.json())['error']
    assert await others(client) == [{'environment': 'builder', 'sent': False}]


@pytest.mark.asyncio
async def test_a_send_that_fails_midway_is_remembered_so_logout_covers_it(builder, gh):
    client, app, _, helper = builder
    await log_in(client, app, gh)

    real_call = helper.call

    async def drop(request, timeout=15):
        if request.get('operation') != 'gh-token':
            return await real_call(request, timeout=timeout)
        raise OSError('connection reset')

    helper.call = drop
    assert (await send(client, 'builder')).status == 502
    assert await others(client) == [{'environment': 'builder', 'sent': True}]


@pytest.mark.asyncio
async def test_a_send_after_logout_delivers_nothing_and_is_not_remembered(builder, gh):
    client, app, builder_gh, _ = builder
    assert (await send(client, 'builder')).status == 502
    assert not (builder_gh / 'hosts.yml').exists()
    assert await others(client) == [{'environment': 'builder', 'sent': False}]


async def logged_out(client):
    return await (await post(client, '/api/github/logout')).json()


@pytest.mark.asyncio
@pytest.mark.parametrize('change', [{'type': 'ssh', 'host': 'new.example'}, None], ids=['retargeted', 'removed'])
async def test_a_sent_environment_that_moved_or_went_is_not_reported_as_logged_out(builder, gh, change):
    client, app, builder_gh, helper = builder
    rt = app['runtime']
    rt.targets['builder'] = rt.sessions['other']['target'] = {'type': 'ssh', 'host': 'old.example'}
    await log_in(client, app, gh)
    await send(client, 'builder')
    if change:
        rt.targets['builder'] = change
    else:
        del rt.targets['builder']
    helper.requests.clear()
    await background_meta(rt)
    stale = [{'environment': 'builder', 'target': 'ssh old.example'}]
    assert (await (await client.get('/api/github')).json())['stale'] == stale
    status = await logged_out(client)
    assert status['stale'] == stale and token_requests(helper) == []
    assert TOKEN in (builder_gh / 'hosts.yml').read_text()


@pytest.mark.asyncio
@pytest.mark.parametrize('change', [{'type': 'ssh', 'host': 'new.example'}, None], ids=['retargeted', 'removed'])
async def test_a_new_login_does_not_follow_a_sent_environment_that_moved_or_went(builder, gh, change):
    client, app, _, helper = builder
    rt = app['runtime']
    rt.targets['builder'] = {'type': 'ssh', 'host': 'old.example'}
    await log_in(client, app, gh)
    await send(client, 'builder')
    if change:
        rt.targets['builder'] = change
    else:
        del rt.targets['builder']
    helper.requests.clear()
    (gh / 'approve').unlink()
    await log_in(client, app, gh)
    await background_meta(rt)
    assert token_requests(helper) == [] and 'other_errors' not in app['github'].progress()
    status = await (await client.get('/api/github')).json()
    assert status.get('others', []) == ([{'environment': 'builder', 'sent': False}] if change else [])
    assert status['stale'] == [{'environment': 'builder', 'target': 'ssh old.example'}]


@pytest.mark.asyncio
async def test_sending_to_the_new_host_keeps_the_record_of_the_old_one(builder, gh):
    client, app, _, _ = builder
    rt = app['runtime']
    rt.targets['builder'] = rt.sessions['other']['target'] = {'type': 'ssh', 'host': 'old.example'}
    await log_in(client, app, gh)
    await send(client, 'builder')
    rt.targets['builder'] = rt.sessions['other']['target'] = {'type': 'ssh', 'host': 'new.example'}
    await send(client, 'builder')
    status = await logged_out(client)
    assert status['others'] == [{'environment': 'builder', 'sent': False}]
    assert status['stale'] == [{'environment': 'builder', 'target': 'ssh old.example'}]


@pytest.mark.asyncio
async def test_a_retargeted_default_gets_the_login_and_the_old_host_is_still_named(builder, gh):
    client, app, _, _ = builder
    rt = app['runtime']
    workers_gh = rt.remotes['child'].config
    rt.targets['workers'] = rt.sessions['child']['target'] = {'type': 'ssh', 'host': 'old.example'}
    await log_in(client, app, gh)
    rt.targets['workers'] = rt.sessions['child']['target'] = {'type': 'ssh', 'host': 'new.example'}
    (workers_gh / 'hosts.yml').unlink()
    (gh / 'approve').unlink()
    await log_in(client, app, gh)
    assert TOKEN in (workers_gh / 'hosts.yml').read_text()
    status = await logged_out(client)
    assert status['target']['logged_in'] is False
    assert status['stale'] == [{'environment': 'workers', 'target': 'ssh old.example'}]


@pytest.mark.asyncio
async def test_an_old_target_is_warned_about_until_the_user_forgets_it(builder, gh):
    client, app, _, _ = builder
    rt = app['runtime']
    rt.targets['builder'] = {'type': 'kubernetes', 'namespace': 'ci', 'selector': 'app=worker', 'context': 'east'}
    await log_in(client, app, gh)
    await send(client, 'builder')
    del rt.targets['builder']
    where = 'kubernetes ci/app=worker (context east)'
    assert (await logged_out(client))['stale'] == [{'environment': 'builder', 'target': where}]
    response = await client.post('/api/github/forget', json={'environment': 'builder', 'target': where},
                                 headers={'Origin': client.origin})
    assert response.status == 200 and 'stale' not in await response.json()
    assert 'stale' not in await (await client.get('/api/github')).json()
    assert TOKEN not in (app['github_targets'].path).read_text()


def test_agents_cannot_queue_a_gh_token_write(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path))
    from devbox.remote import remote
    queue = tmp_path / 'requests'
    queue.mkdir()
    ident = 'b' * 32
    (queue / (ident + '.json')).write_text('{"operation": "gh-token", "action": "write", "token": "x"}')
    remote.snapshot([], {})
    assert 'Only the user' in (queue / (ident + '.response')).read_text()


def test_gh_token_feature_announced_and_bundled():
    from devbox.install import bootstrap, release
    assert 'gh-token' in release.FEATURES
    assert 'devbox/secrets/gh_token.py' in bootstrap.BUNDLE_APP_FILES
