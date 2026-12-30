import asyncio
import json
import os
from pathlib import Path
import pytest
from aiohttp.test_utils import TestClient, TestServer
from unittest.mock import AsyncMock

from devbox.runtime import browser
from devbox.runtime.browser import Browser, resolve_target, validate_url
from devbox.store import environments
from devbox.runtime import runtime
from devbox.gateway import server


def test_environment_validation(state):
    path = state / 'environments.yaml'
    path.write_text('environments:\n  host:\n    type: ssh\n    host: "-oProxyCommand=bad"\n')
    with pytest.raises(ValueError):
        environments.load()
    path.write_text('environments:\n  host:\n    type: ssh\n    host: my-server\n')
    assert environments.load()['host']['host'] == 'my-server'


def test_ssh_command_arguments_are_quoted():
    command = environments.transport({'type': 'ssh', 'host': 'server'}, ['printf', '$(touch /tmp/unsafe)'])
    assert command[-1] == "printf '$(touch /tmp/unsafe)'"


def test_kubernetes_context_is_optional(state):
    base = '    type: kubernetes\n    namespace: n\n    selector: app=x\n    container: main\n'
    path = state / 'environments.yaml'
    path.write_text('environments:\n  pod:\n' + base)
    assert 'context' not in environments.load()['pod']
    path.write_text('environments:\n  pod:\n' + base + '    context: dev\n')
    assert environments.load()['pod']['context'] == 'dev'
    path.write_text('environments:\n  pod:\n' + base + '    context: "-bad"\n')
    with pytest.raises(ValueError, match='context'):
        environments.load()
    path.write_text('environments:\n  pod:\n    type: kubernetes\n    namespace: n\n')
    with pytest.raises(ValueError, match='selector'):
        environments.load()


@pytest.fixture
def incluster(tmp_path, monkeypatch):
    sa = tmp_path / 'sa'
    sa.mkdir()
    (sa / 'token').write_text('tok')
    (sa / 'ca.crt').write_text('ca')
    monkeypatch.setattr(environments, 'SA_DIR', sa)
    monkeypatch.setattr(environments, '_incluster_kubeconfig', None)
    monkeypatch.setenv('KUBERNETES_SERVICE_HOST', '10.0.0.1')
    monkeypatch.setenv('KUBERNETES_SERVICE_PORT', '443')
    return sa


def test_incluster_never_inherits_kubeconfig(incluster, tmp_path, monkeypatch):
    monkeypatch.setenv('KUBECONFIG', str(tmp_path / 'admin'))
    monkeypatch.setenv('HOME', str(tmp_path))
    config = {'type': 'kubernetes', 'namespace': 'n', 'pod': 'p', 'container': 'main'}
    argv = environments.transport(config, ['true'])
    assert '--context' not in argv and argv[1] == '--kubeconfig'
    path = Path(argv[2])
    assert path != tmp_path / 'admin' and path != tmp_path / '.kube' / 'config'
    doc = json.loads(path.read_text())
    assert doc['clusters'][0]['cluster']['server'] == 'https://10.0.0.1:443'
    assert doc['users'][0]['user'] == {'tokenFile': str(incluster / 'token')}


def test_incluster_fails_without_token(incluster):
    (incluster / 'token').unlink()
    config = {'type': 'kubernetes', 'namespace': 'n', 'pod': 'p', 'container': 'main'}
    with pytest.raises(ValueError, match='token'):
        environments.transport(config, ['true'])


def test_kubernetes_transport_context_flag(incluster):
    config = {'type': 'kubernetes', 'namespace': 'n', 'pod': 'p', 'container': 'main'}
    assert environments.transport(config, ['true'])[3:] == ['-n', 'n', 'exec', '-i', 'p', '-c', 'main', '--', 'true']
    argv = environments.transport({**config, 'context': 'c'}, ['true'], tty=True)
    assert argv[:5] == ['kubectl', '--context', 'c', '-n', 'n'] and '-it' in argv


@pytest.mark.asyncio
async def test_resolve_omits_context_without_one(monkeypatch, incluster):
    pod = {'metadata': {'name': 'a', 'uid': '1'}, 'status': {'phase': 'Running', 'containerStatuses': [{'name': 'main', 'ready': True}]}}
    run = AsyncMock(return_value=json.dumps({'items': [pod]}).encode())
    monkeypatch.setattr(environments, 'run', run)
    result = await environments.resolve({'type': 'kubernetes', 'namespace': 'n', 'selector': 'app=x', 'container': 'main'})
    assert result['pod'] == 'a' and '--context' not in run.call_args[0][0] and '--kubeconfig' in run.call_args[0][0]


@pytest.mark.asyncio
async def test_ambiguous_pods_rejected(monkeypatch):
    pod = {'metadata': {'name': 'a', 'uid': '1'}, 'status': {'phase': 'Running', 'containerStatuses': [{'name': 'main', 'ready': True}]}}
    monkeypatch.setattr(environments, 'run', AsyncMock(return_value=json.dumps({'items': [pod, pod]}).encode()))
    with pytest.raises(ValueError, match='found 2'):
        await environments.resolve({'type': 'kubernetes', 'context': 'c', 'namespace': 'n', 'selector': 'app=x', 'container': 'main'})


@pytest.mark.parametrize('url,target', [
    ('https://github.com/o/r/pull/1', 'local'),
    ('https://docs.example.com/x', 'local'),
    ('http://192.168.1.100:8080/', 'local'),
    ('http://localhost:3000/', 'remote'),
    ('http://127.0.0.1:8250/oidc/callback?code=x', 'remote'),
    ('http://[::1]:5173/', 'remote'),
    ('http://app.localhost:3000/', 'remote'),
    ('http://ntfy.default.svc.cluster.local/', 'remote'),
    ('http://openbao.openbao.svc:8200/', 'remote'),
])
def test_auto_target_keeps_container_urls_in_devbox_chrome(url, target, monkeypatch):
    monkeypatch.setattr(browser, 'panel_available', lambda: True)
    assert resolve_target(url, 'auto') == target
    assert resolve_target(url, 'local') == 'local' and resolve_target(url, 'remote') == 'remote'


@pytest.mark.parametrize('target', ['auto', 'remote'])
def test_without_the_panel_every_link_goes_to_the_viewer(target, monkeypatch):
    monkeypatch.setenv('DEVBOX_BROWSER_PANEL', '0')
    assert resolve_target('http://localhost:3000/', target) == 'local'
    assert Browser().status() == {'running': False, 'available': False}


@pytest.mark.asyncio
async def test_without_the_panel_starting_it_explains_why(monkeypatch):
    monkeypatch.setenv('DEVBOX_BROWSER_PANEL', '0')
    with pytest.raises(RuntimeError, match='own browser'):
        await Browser().start()


@pytest.mark.asyncio
async def test_a_native_mac_gateway_opens_links_with_macos_open(monkeypatch):
    calls = []

    async def fake_exec(*argv, **kwargs):
        calls.append(argv)
        proc = AsyncMock()
        proc.wait.return_value = 0
        return proc
    monkeypatch.setenv('DEVBOX_BROWSER_PANEL', '0')
    monkeypatch.setenv('DEVBOX_NATIVE', '1')
    monkeypatch.setattr(browser.sys, 'platform', 'darwin')
    monkeypatch.setattr(browser.asyncio, 'create_subprocess_exec', fake_exec)
    b = Browser()
    result = await b.open('one', 'http://localhost:3000/', 'auto')
    assert result == {'status': 'opened', 'target': 'local'}
    assert calls == [('open', 'http://localhost:3000/')] and not b.requests


@pytest.mark.asyncio
async def test_auto_queues_an_ordinary_link_for_the_viewer():
    result = await Browser().open('one', 'https://example.com/path', 'auto')
    assert result['status'] == 'pending' and result['target'] == 'local'


@pytest.mark.asyncio
async def test_local_link_claim_and_ack():
    browser = Browser()
    result = await browser.open('one', 'https://example.com/path', 'local')
    assert result['status'] == 'pending'
    ident = result['id']
    assert browser.claim('one', ident, 'viewer-1')['claimed']
    assert not browser.claim('one', ident, 'viewer-2')['claimed']
    assert not browser.claim('one', ident, 'viewer-1')['claimed']
    browser.ack('one', ident, 'viewer-1', 'blocked')
    assert browser.pending('one', 'viewer-1', True)['links'][0]['status'] == 'blocked'
    browser.ack('one', ident, 'viewer-1', 'opened')
    assert not browser.pending('one', 'viewer-1', True)['links']
    with pytest.raises(ValueError):
        browser.claim('other', ident, 'viewer-1')


@pytest.mark.parametrize('url', ['file:///etc/passwd', 'javascript:alert(1)', 'https://user:pass@example.com', 'https://example.com\n--flag'])
def test_unsafe_urls_rejected(url):
    with pytest.raises(ValueError):
        validate_url(url)


@pytest.mark.asyncio
async def test_restart_does_not_resume_processes(state):
    rt = runtime.Runtime()
    rt.sessions['one'] = {'name': 'one', 'port': 7690, 'connection': 'connected', 'environment': 'local', 'target': {'type': 'local'}, 'cwd': str(state), 'started_at': 1}
    rt.save()
    restored = runtime.Runtime()
    assert restored.sessions['one']['connection'] == 'stopped'
    assert restored.children == {}
    assert restored.to_restore == ['one']


@pytest.mark.asyncio
async def test_restore_recreates_local_sessions_and_only_reattaches_remote(state, monkeypatch):
    rt = runtime.Runtime()
    for name, kind in (('one', 'local'), ('two', 'remote')):
        rt.sessions[name] = {'name': name, 'port': 7690, 'connection': 'connected', 'environment': kind,
                             'target': {'type': kind}, 'cwd': str(state), 'started_at': 1}
    rt.save()
    restored = runtime.Runtime()
    calls = []

    async def ensure(name, target, cwd, restoring=False):
        calls.append(('ensure', name))
    monkeypatch.setattr(restored, 'ensure', ensure)
    monkeypatch.setattr(runtime.child_session, 'restore_session', lambda name, cwd: calls.append(('zellij', name)))
    await restored.restore()
    await asyncio.gather(*restored._restore_tasks.values())
    # Remote: ensure (reattach) only; no zellij is created or deleted for it.
    assert calls == [('ensure', 'one'), ('zellij', 'one'), ('ensure', 'two')]
    assert restored.to_restore == []


def _remote_runtime(state, monkeypatch):
    rt = runtime.Runtime()
    rt.sessions['two'] = {'name': 'two', 'port': 7690, 'connection': 'connected', 'environment': 'remote',
                          'target': {'type': 'remote'}, 'cwd': str(state), 'started_at': 1}
    rt.save()
    restored = runtime.Runtime()
    monkeypatch.setattr(restored, 'RESTORE_BACKOFF', (0, 0))
    return restored


@pytest.mark.asyncio
async def test_unreachable_remote_is_retried_then_connects(state, monkeypatch):
    restored = _remote_runtime(state, monkeypatch)
    tries = []

    async def ensure(name, target, cwd, restoring=False):
        tries.append(name)
        if len(tries) < 3:
            raise RuntimeError('ssh: no route')
        restored.sessions[name] = {**restored.sessions[name], 'connection': 'connected'}
        restored.sessions[name].pop('restore_status', None)
    monkeypatch.setattr(restored, 'ensure', ensure)
    await restored.restore()
    await asyncio.gather(*restored._restore_tasks.values())
    assert len(tries) == 3
    assert restored.sessions['two']['connection'] == 'connected'


@pytest.mark.asyncio
async def test_unreachable_remote_left_disconnected_after_bounded_retries(state, monkeypatch):
    restored = _remote_runtime(state, monkeypatch)
    tries = []

    async def ensure(name, target, cwd, restoring=False):
        tries.append(name)
        raise RuntimeError('ssh: no route')
    monkeypatch.setattr(restored, 'ensure', ensure)
    await restored.restore()  # returns without waiting for the retries
    await asyncio.gather(*restored._restore_tasks.values())
    entry = restored.sessions['two']
    assert len(tries) == 3  # first try + 2 backoff retries
    assert entry['connection'] == 'disconnected'
    assert 'gave up' in entry['restore_status'] and 'no route' in entry['restore_status']
    assert not entry.get('restore_pending')


@pytest.mark.asyncio
async def test_pending_remote_restore_survives_another_restart(state, monkeypatch):
    restored = _remote_runtime(state, monkeypatch)
    monkeypatch.setattr(restored, 'RESTORE_BACKOFF', (3600,))

    async def ensure(name, target, cwd, restoring=False):
        raise RuntimeError('down')
    monkeypatch.setattr(restored, 'ensure', ensure)
    await restored.restore()
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    await restored.close()
    restored.save()
    assert runtime.Runtime().to_restore == ['two']


@pytest.mark.asyncio
async def test_slow_remote_does_not_block_local_restore(state, monkeypatch):
    rt = runtime.Runtime()
    for name, kind in (('one', 'local'), ('two', 'remote')):
        rt.sessions[name] = {'name': name, 'port': 7690, 'connection': 'connected', 'environment': kind,
                             'target': {'type': kind}, 'cwd': str(state), 'started_at': 1}
    rt.save()
    restored = runtime.Runtime()
    done = []

    async def ensure(name, target, cwd, restoring=False):
        if name == 'two':
            await asyncio.sleep(3600)
        done.append(name)
    monkeypatch.setattr(restored, 'ensure', ensure)
    monkeypatch.setattr(runtime.child_session, 'restore_session', lambda name, cwd: None)
    await asyncio.wait_for(restored.restore(), 5)
    assert done == ['one']
    await restored.close()


@pytest.mark.asyncio
async def test_graceful_shutdown_marks_connected_sessions_for_restore(state):
    rt = runtime.Runtime()
    rt.sessions['one'] = {'name': 'one', 'port': 7690, 'connection': 'connected', 'environment': 'local', 'target': {'type': 'local'}, 'cwd': str(state), 'started_at': 1}
    rt.sessions['two'] = {**rt.sessions['one'], 'name': 'two', 'connection': 'disconnected'}
    await rt.close()
    rt.save()
    assert runtime.Runtime().to_restore == ['one']


@pytest.mark.asyncio
async def test_gateway_auth_csrf_and_session_notes(state):
    rt = runtime.Runtime()
    rt.sessions['one'] = {'name': 'one', 'uid': 'e' * 32, 'port': 7690, 'connection': 'stopped', 'environment': 'local', 'target': {'type': 'local'}, 'cwd': str(state), 'started_at': 1}
    rt.save()
    app = server.create_app(rt)
    async with TestClient(TestServer(app)) as client:
        assert (await client.get('/healthz')).status == 200
        assert (await client.get('/api/sessions')).status == 401
        auth = {'Authorization': 'Bearer ' + app['token']}
        r = await client.get('/api/sessions', headers=auth)
        assert r.status == 200
        assert (await r.json())[0]['connection'] == 'stopped'
        r = await client.post('/api/sessions/one/open', headers={**auth, 'Origin': 'https://evil.example'}, json={'url': 'https://example.com', 'target': 'local'})
        assert r.status == 403
        r = await client.get('/api/sessions/one/notes', headers=auth)
        version = (await r.json())['version']
        assert (await client.put('/api/sessions/one/notes', headers=auth, json={'content': 'first', 'base_version': version})).status == 200
        assert (await client.put('/api/sessions/one/notes', headers=auth, json={'content': 'second', 'base_version': version})).status == 409
        assert (await client.get('/static/%2e%2e/server.py', headers=auth)).status == 404
        assert (await client.get('/s/%s/' % ('e' * 32), headers=auth)).status == 503
        r = await client.post('/api/sessions/one/open', headers=auth, json={'url': 'https://example.com', 'target': 'local'})
        assert (await r.json())['status'] == 'pending'
        assert (await client.post('/api/sessions/one/open', headers=auth, json={'url': 'javascript:alert(1)', 'target': 'remote'})).status == 400
        assert (await client.delete('/api/browser', headers=auth)).status == 200
        rt.kill = AsyncMock()
        assert (await client.delete('/api/sessions/one', headers=auth)).status == 204
        rt.kill.assert_awaited_once_with('one', by='user')


@pytest.mark.asyncio
async def test_remote_bootstrap_program_compiles(state, monkeypatch):
    from devbox.install import bootstrap
    captured = {}
    async def fake_run(argv, data=None, timeout=None):
        captured['program'] = argv[-1]
        captured['data'] = data
        return b'ok'
    monkeypatch.setattr(environments, 'run', fake_run)
    await bootstrap.bootstrap({'type': 'local'})
    compile(captured['program'], '<bootstrap>', 'exec')
    import base64,io,tarfile
    with tarfile.open(fileobj=io.BytesIO(base64.b64decode(captured['data']))) as tar:
        assert 'devbox/agents/agent_process.py' in tar.getnames()
        assert 'plugins/devbox/skills/devbox-browser/SKILL.md' in tar.getnames()
        assert {'devbox/messaging/messages.py', 'devbox/store/events.py', 'devbox/agents/pane_input.py', 'devbox/agents/prompt_templates.py', 'plugins/devbox/skills/devbox-msg/SKILL.md', '.claude-plugin/marketplace.json'} <= set(tar.getnames())


def test_browser_vnc_fits_whole_desktop():
    b = Browser()
    assert b.xvfb_command()[:5] == ['Xvfb', ':99', '-screen', '0', '1440x900x24']
    assert '-xrandr' not in b.x11vnc_command()
    js = (Path(__file__).resolve().parents[3] / 'app/web/ui/terminal/browser-panel.js').read_text()
    assert '/browser/vnc.html?autoconnect=true&resize=scale&path=browser/websockify' in js
    assert 'resize=remote' not in js


def _kill_runtime(state, states, links):
    from devbox.store import devbox_store as store
    rt = runtime.Runtime()
    for name in ('pm', 'a', 'b', 'c', 'other'):
        rt.sessions[name] = {'name': name, 'port': 1, 'connection': 'stopped', 'environment': 'local',
                             'target': {'type': 'local'}, 'cwd': str(state), 'started_at': 1}
        store.update_meta(name, {'parent': links[name]} if name in links else {})
    rt.save()
    rt.status = lambda n: {'state': states.get(n, 'working')}
    rt.kill = AsyncMock()
    return rt


@pytest.mark.asyncio
async def test_kill_guards_unknown_and_self(state):
    rt = _kill_runtime(state, {}, {'other': 'pm'})
    with pytest.raises(ValueError, match='--self'):
        await rt.operation('pm', 'kill', {'names': ['pm']})
    with pytest.raises(ValueError, match='Unknown session'):
        await rt.operation('pm', 'kill', {'names': ['nope']})
    rt.kill.assert_not_awaited()
    assert (await rt.operation('pm', 'kill', {'names': ['other']})) == {'ended': ['other']}
    rt.kill.assert_awaited_once_with('other', by='pm')


@pytest.mark.asyncio
async def test_kill_self_replies_before_ending(state):
    rt = _kill_runtime(state, {}, {})
    result = await rt.operation('pm', 'kill', {'names': ['pm'], 'self': True, 'delay': 0})
    assert result == {'ended': ['pm']}
    rt.kill.assert_not_awaited()
    await asyncio.gather(*rt._deferred) if rt._deferred else await asyncio.sleep(0.05)
    await asyncio.sleep(0.05)
    rt.kill.assert_awaited_once_with('pm')


@pytest.mark.asyncio
async def test_kill_children_filters_by_parent_and_state(state, monkeypatch):
    from devbox.messaging import messages
    rt = _kill_runtime(state, {'a': 'done', 'b': 'working', 'c': 'idle', 'other': 'done'},
                       {'a': 'pm', 'b': 'pm', 'c': 'pm:2'})
    monkeypatch.setattr(messages, 'pending', lambda n, pane, urgent_only=False: [1] if n == 'c' else [])
    assert await rt.operation('pm', 'kill', {'children': True, 'dry_run': True}) == {'would_end': ['a']}
    rt.kill.assert_not_awaited()
    assert await rt.operation('pm', 'kill', {'children': True}) == {'ended': ['a']}
    rt.kill.assert_awaited_once_with('a', by='pm')


@pytest.mark.asyncio
async def test_kill_restriction(state):
    rt = _kill_runtime(state, {}, {'a': 'pm', 'b': 'a'})
    with pytest.raises(ValueError, match='not a child'):
        await rt.operation('pm', 'kill', {'names': ['other']})
    assert await rt.operation('pm', 'kill', {'names': ['a', 'b']}) == {'ended': ['a', 'b']}
    assert await rt.operation('pm', 'kill', {'names': ['other']}, restricted=False) == {'ended': ['other']}
    assert (await rt.operation('pm', 'kill', {'names': ['pm'], 'self': True, 'delay': 0}))['ended'] == ['pm']
    await asyncio.sleep(0.05)


@pytest.mark.asyncio
async def test_socket_kill_of_non_child_refused_without_client_flag(state, short_dir):
    rt = _kill_runtime(state, {}, {'a': 'pm'})
    app = server.create_app(rt)
    app['socket'] = os.path.join(short_dir, 's.sock')
    from aiohttp import web
    runner = web.AppRunner(app)
    await runner.setup()
    await web.UnixSite(runner, app['socket']).start()
    import aiohttp
    async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=app['socket'])) as http:
        r = await http.post('http://x/api/sessions/pm/kill', json={'names': ['other']})
        assert r.status == 400 and 'not a child' in (await r.text())
        r = await http.post('http://x/api/sessions/pm/kill', json={'names': ['a']})
        assert r.status == 200
    rt.kill.assert_awaited_once_with('a', by='pm')
    await runner.cleanup()


from devbox.install import bootstrap


def _hello_remote(monkeypatch, hellos, auto=True):
    """A Remote whose helper answers each hello from `hellos`; returns (remote, bootstraps)."""
    from devbox.install import bootstrap
    from devbox.install import release
    remote = runtime.Remote({'type': 'ssh', 'auto_bootstrap': auto})
    answers = iter(hellos)
    opened, boots = [], []

    async def fake_open():
        opened.append(1)
        return next(answers)

    async def fake_boot(config):
        boots.append(config)

    monkeypatch.setattr(remote, '_open', fake_open)
    monkeypatch.setattr(remote, 'close', AsyncMock())
    monkeypatch.setattr(bootstrap, 'bootstrap', fake_boot)
    return remote, boots, release


def test_matching_version_does_not_bootstrap(monkeypatch):
    from devbox.install import release
    remote, boots, _ = _hello_remote(monkeypatch, [
        {'version': release.version(), 'bundle': bootstrap.bundle_hash(), 'protocol': release.PROTOCOL}])
    asyncio.run(remote.connect())
    assert boots == []


def test_version_mismatch_bootstraps_once_then_reconnects(monkeypatch):
    from devbox.install import release
    remote, boots, _ = _hello_remote(monkeypatch, [
        {'version': '0.0.1', 'protocol': release.PROTOCOL},
        {'version': release.version(), 'bundle': bootstrap.bundle_hash(), 'protocol': release.PROTOCOL}])
    asyncio.run(remote.connect())
    assert len(boots) == 1


def test_previous_protocol_is_accepted(monkeypatch):
    from devbox.install import release
    remote, boots, _ = _hello_remote(monkeypatch, [
        {'version': release.version(), 'bundle': bootstrap.bundle_hash(), 'protocol': release.PROTOCOL - 1}])
    asyncio.run(remote.connect())


def test_legacy_helper_is_bootstrapped(monkeypatch):
    from devbox.install import release
    remote, boots, _ = _hello_remote(monkeypatch, [
        {'version': 1},
        {'version': release.version(), 'bundle': bootstrap.bundle_hash(), 'protocol': release.PROTOCOL}])
    asyncio.run(remote.connect())
    assert len(boots) == 1


def test_older_protocol_is_refused_with_a_clear_error(monkeypatch):
    from devbox.install import release
    remote, boots, _ = _hello_remote(monkeypatch, [
        {'version': release.version(), 'bundle': bootstrap.bundle_hash(), 'protocol': release.PROTOCOL - 2}])
    with pytest.raises(ValueError, match='protocol'):
        asyncio.run(remote.connect())


def test_helper_reports_release_version():
    from devbox.install import release
    from devbox.remote import remote
    from devbox.runtime import spawn
    import shutil
    if not (shutil.which('zellij') and shutil.which('python3')):
        pytest.skip('hello needs zellij')
    from devbox.agents import pi_install
    assert remote.rpc({'operation': 'hello'}) == {'version': release.version(), 'bundle': release.bundle(), 'protocol': release.PROTOCOL,
                                                  'features': [f for f in release.FEATURES if f != 'watch' or spawn.can_watch()],
                                                  'pi_extension': pi_install.EXTENSION_VERSION, 'pi_bridge': pi_install.BRIDGE_VERSION}


def test_mismatch_without_auto_bootstrap_warns_and_connects(monkeypatch, capsys):
    from devbox.install import release
    remote, boots, _ = _hello_remote(monkeypatch, [
        {'version': '0.0.1', 'protocol': release.PROTOCOL}], auto=False)
    asyncio.run(remote.connect())
    assert boots == []
    assert 'auto_bootstrap' in capsys.readouterr().err


def test_mismatch_without_auto_bootstrap_still_refuses_old_protocol(monkeypatch):
    from devbox.install import release
    remote, boots, _ = _hello_remote(monkeypatch, [
        {'version': '0.0.1', 'protocol': release.PROTOCOL - 2}], auto=False)
    with pytest.raises(ValueError, match='protocol'):
        asyncio.run(remote.connect())
    assert boots == []


@pytest.mark.parametrize('key', ['auto_bootstrap', 'claude_remote_control', 'claude_in_chrome'])
def test_environment_flags_must_be_boolean(tmp_path, key):
    f = tmp_path / 'e.yaml'
    f.write_text(f'environments:\n  s:\n    type: ssh\n    host: h\n    {key}: "yes"\n')
    with pytest.raises(ValueError, match=key):
        environments.load(str(f))
    f.write_text(f'environments:\n  s:\n    type: ssh\n    host: h\n    {key}: true\n')
    assert environments.load(str(f))['s'][key] is True


class _DeadRemote:
    async def call(self, request):
        raise RuntimeError('pod gone')

    async def close(self):
        pass


async def _fail_transport(rt, name):
    """Run one poll pass against a remote whose transport has died."""
    rt.remotes[name] = _DeadRemote()
    rt.sessions[name]['connection'] = 'connected'
    task = asyncio.create_task(rt.poll())
    for _ in range(5):
        await asyncio.sleep(0)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_failed_transport_reattaches_to_new_pod(state, monkeypatch):
    rt = _remote_runtime(state, monkeypatch)
    rt.sessions['two']['connection'] = 'stopped'
    tries = []

    async def ensure(name, target, cwd, restoring=False):
        tries.append(name)
        rt.sessions[name]['connection'] = 'connected'
    monkeypatch.setattr(rt, 'ensure', ensure)
    await _fail_transport(rt, 'two')
    await asyncio.gather(*rt._restore_tasks.values())
    assert tries == ['two']
    assert rt.sessions['two']['connection'] == 'connected'


@pytest.mark.asyncio
async def test_down_target_is_retried_with_backoff_only(state, monkeypatch):
    rt = _remote_runtime(state, monkeypatch)
    tries = []

    async def ensure(name, target, cwd, restoring=False):
        tries.append(name)
        raise RuntimeError('pod not ready')
    monkeypatch.setattr(rt, 'ensure', ensure)
    await _fail_transport(rt, 'two')
    await asyncio.gather(*rt._restore_tasks.values())
    assert len(tries) == 3  # bounded, not every poll tick
    assert 'gave up' in rt.sessions['two']['restore_status']


@pytest.mark.asyncio
async def test_session_ended_during_retry_is_not_restored(state, monkeypatch):
    rt = _remote_runtime(state, monkeypatch)
    monkeypatch.setattr(rt, 'RESTORE_BACKOFF', (3600,))
    tries = []

    async def ensure(name, target, cwd, restoring=False):
        tries.append(name)
        raise RuntimeError('down')
    monkeypatch.setattr(rt, 'ensure', ensure)
    await _fail_transport(rt, 'two')
    assert tries == ['two']
    rt.cancel_restore('two')
    await asyncio.gather(*[t for t in rt._restore_tasks.values()], return_exceptions=True)
    assert 'two' not in rt._restore_tasks and tries == ['two']
    assert not rt.sessions['two'].get('restore_pending')


@pytest.mark.asyncio
async def test_local_session_is_not_reattached(state, monkeypatch):
    rt = _remote_runtime(state, monkeypatch)
    rt.sessions['two']['target'] = {'type': 'local'}
    rt.reattach('two')
    assert rt._restore_tasks == {}


class _RelayRemote:
    """A remote session's control connection: queues REQUESTS until answered."""
    def __init__(self, name, requests=()):
        self.name, self.requests, self.answers, self.snapshots = name, list(requests), {}, 0
        self.features = frozenset()

    async def call(self, data, timeout=15):
        if data['operation'] != 'snapshot':
            return {'ok': True}
        self.snapshots += 1
        self.answers.update(data['responses'])
        return {'states': {self.name: {'state': 'idle', 'agents': []}},
                'requests': [r for r in self.requests if r['id'] not in self.answers]}

    async def close(self):
        pass


def _relay_runtime(state, *names):
    rt = runtime.Runtime()
    for port, name in enumerate(names, 7690):
        rt.sessions[name] = {'name': name, 'port': port, 'connection': 'connected', 'environment': 'workers',
                             'target': {'type': 'kubernetes'}, 'cwd': str(state), 'started_at': 1}
    return rt


def _request(ident, session, operation, args):
    return {'id': ident * 32, 'session': session, 'operation': operation, 'args': args}


async def _until(predicate, limit=5):
    async def wait():
        while not predicate():
            await asyncio.sleep(.05)
    await asyncio.wait_for(wait(), limit)


@pytest.mark.asyncio
async def test_hanging_relay_request_does_not_stall_others(state, monkeypatch):
    rt = _relay_runtime(state, 'a', 'b')
    stuck, other = _request('a', 'a', 'msg-who', {}), _request('b', 'b', 'msg-who', {})
    rt.remotes = {'a': _RelayRemote('a', [stuck]), 'b': _RelayRemote('b', [other])}
    forever = asyncio.Event()

    async def operation(name, op, args, restricted=True):
        if name == 'a':
            await forever.wait()
        return {'me': name}
    monkeypatch.setattr(rt, 'operation', operation)
    monkeypatch.setattr(rt, 'RELAY_TIMEOUT', 1.5)
    poll = asyncio.create_task(rt.poll())
    try:
        await _until(lambda: other['id'] in rt.remotes['b'].answers)
        assert rt.remotes['b'].answers[other['id']] == {'me': 'b'}
        assert stuck['id'] not in rt.remotes['a'].answers and len(rt._relay_tasks) == 1  # started once, still running
        await _until(lambda: stuck['id'] in rt.remotes['a'].answers)
        assert 'did not finish' in rt.remotes['a'].answers[stuck['id']]['error']
        ticks = rt.remotes['b'].snapshots
        await _until(lambda: rt.remotes['b'].snapshots > ticks)  # the poll cycle is still running
    finally:
        poll.cancel()
        await asyncio.gather(poll, return_exceptions=True)
        await rt.close()


@pytest.mark.asyncio
async def test_relayed_kill_of_remote_child_completes(state):
    """A remote parent spawns a remote child, then kills it over the relay (#166)."""
    from devbox.store import devbox_store as store
    rt = _relay_runtime(state, 'pm', 'probe')
    store.update_meta('probe', {'parent': 'pm'})
    kill = _request('c', 'pm', 'kill', {'names': ['probe']})
    rt.remotes = {'pm': _RelayRemote('pm', [kill]), 'probe': _RelayRemote('probe')}
    poll = asyncio.create_task(rt.poll())
    try:
        await _until(lambda: kill['id'] in rt.remotes['pm'].answers)
        assert rt.remotes['pm'].answers[kill['id']] == {'ended': ['probe']}
        assert 'probe' not in rt.sessions and not poll.done()
    finally:
        poll.cancel()
        await asyncio.gather(poll, return_exceptions=True)


@pytest.mark.asyncio
async def test_remote_call_that_never_answers_is_bounded():
    remote = runtime.Remote({})
    remote.proc = await asyncio.create_subprocess_exec('sleep', '30', stdin=asyncio.subprocess.PIPE,
                                                       stdout=asyncio.subprocess.PIPE)
    with pytest.raises(RuntimeError, match='did not answer kill'):
        await remote.call({'operation': 'kill', 'session': 'probe'}, timeout=.2)
    await remote.proc.wait()  # dropped, so later calls fail fast instead of reading a stale answer
    with pytest.raises(RuntimeError, match='offline'):
        await remote.call({'operation': 'snapshot'})


def test_snapshot_skips_a_request_removed_while_listing(state, monkeypatch):
    """Sessions share the helper's queue, so another snapshot can answer a listed request first."""
    from devbox.remote import remote
    queue = Path(state / 'state' / 'requests')
    queue.mkdir(parents=True)
    (queue / 'kept.json').write_text(json.dumps({'id': 'k', 'session': 'a'}))
    listed = Path.glob
    monkeypatch.setattr(Path, 'glob', lambda self, pattern: [self / 'gone.json', *listed(self, pattern)])
    assert remote.snapshot([], {})['requests'] == [{'id': 'k', 'session': 'a'}]


def test_remote_check_defaults_to_workspace_and_trusts_under_roots(tmp_path, monkeypatch):
    from devbox.remote import remote
    home, workspace = tmp_path / 'home', tmp_path / 'ws'
    home.mkdir(); workspace.mkdir()
    trusted = []
    monkeypatch.setenv('DEVBOX_WORKSPACE', str(workspace))
    monkeypatch.setattr(remote.Path, 'home', lambda: home)
    monkeypatch.setattr(remote.child_session, 'trust_under_roots', trusted.append)
    assert remote.rpc({'operation': 'check'}) == {'cwd': str(workspace)}
    assert trusted == [str(workspace)]
    monkeypatch.delenv('DEVBOX_WORKSPACE')
    assert remote.rpc({'operation': 'check'}) == {'cwd': str(home)}
    assert trusted == [str(workspace)]  # $HOME is never pre-trusted


def test_remote_check_falls_back_to_existing_parent_only_on_restore(tmp_path):
    from devbox.remote import remote
    gone = tmp_path / 'removed-worktree'
    with pytest.raises(ValueError, match='does not exist'):
        remote.rpc({'operation': 'check', 'cwd': str(gone)})
    assert remote.rpc({'operation': 'check', 'cwd': str(gone), 'fallback': True}) == {'cwd': str(tmp_path)}


@pytest.mark.asyncio
@pytest.mark.parametrize('reachable', [True, False])
async def test_kill_disconnected_remote_session_always_succeeds(state, monkeypatch, reachable):
    rt = _remote_runtime(state, monkeypatch)
    rt.sessions['two'] = {'name': 'two', 'port': 7690, 'connection': 'disconnected', 'environment': 'remote',
                          'target': {'type': 'remote'}, 'cwd': str(state), 'started_at': 1}
    rt.targets['remote'] = {'type': 'remote'}
    calls = []

    async def resolve(target):
        if not reachable:
            raise OSError('pod gone')
        return {'type': 'remote'}

    class FakeRemote:
        features = frozenset()
        def __init__(self, config): pass
        async def connect(self): calls.append('connect')
        async def call(self, data): calls.append(data)
        async def close(self): calls.append('close')

    monkeypatch.setattr(runtime.environments, 'resolve', resolve)
    monkeypatch.setattr(runtime, 'Remote', FakeRemote)
    await rt.kill('two')
    assert 'two' not in rt.sessions
    assert ({'operation': 'kill', 'session': 'two'} in calls) == reachable


@pytest.mark.asyncio
async def test_kill_logs_child_ended_to_the_parent_with_state_and_pr(state, monkeypatch):
    from devbox.store import events
    from devbox.ci import pr_watcher
    rt = runtime.Runtime()
    for name in ('pm', 'kid'):
        rt.sessions[name] = {'name': name, 'port': 7690, 'connection': 'connected', 'environment': 'local',
                             'target': {'type': 'local'}, 'cwd': str(state), 'started_at': 1}
    runtime.store.update_meta('pm', {})
    runtime.store.update_meta('kid', {'parent': 'pm:1'})
    store_pr = {'acme/x#7': {'session': 'kid', 'merged': False}, 'acme/x#3': {'session': 'other'}}
    monkeypatch.setattr(pr_watcher, '_load', lambda: store_pr)
    monkeypatch.setattr(rt, 'status', lambda n: {'state': 'working'})

    async def fake_run(*a, **k): return ''
    monkeypatch.setattr(runtime.environments, 'run', fake_run)
    await rt.kill('kid')
    [event] = events.read('pm', 'child_ended')
    assert (event['child'], event['state'], event['pr']) == ('kid', 'working', 'acme/x#7')

    runtime.store.update_meta('kid2', {'parent': 'pm'})
    rt.sessions['kid2'] = {**rt.sessions['pm'], 'name': 'kid2'}
    store_pr.clear()
    await rt.kill('kid2')
    assert events.read('pm', 'child_ended')[-1]['pr'] is None


@pytest.mark.asyncio
async def test_kill_indexes_the_session_in_history_with_its_prs_and_epic(state, monkeypatch):
    from devbox.store import history
    rt = runtime.Runtime()
    for name in ('pm', 'kid'):
        rt.sessions[name] = {'name': name, 'port': 7690, 'connection': 'connected', 'environment': 'local',
                             'target': {'type': 'local'}, 'cwd': str(state), 'started_at': 50}
    runtime.store.update_meta('pm', {})
    runtime.store.update_meta('kid', {'parent': 'pm'})
    epic = {'provider': 'github', 'key': 'acme/x#1', 'title': 'Epic', 'url': 'https://github.com/acme/x/issues/1'}
    pr = {'ref': 'acme/x#7', 'state': 'MERGED', 'lifecycle': 'merged', 'updated_at': 1,
          'issue': {'ref': 'acme/x#4', 'url': 'https://github.com/acme/x/issues/4', 'title': 'Four', 'state': 'CLOSED', 'parent': epic}}
    Path(runtime.store.state_dir(), 'pr-status.json').write_text(json.dumps({'kid': {**pr, 'prs': [pr]}}))
    monkeypatch.setattr(rt, 'status', lambda n: {'state': 'done'})

    async def fake_run(*a, **k): return ''
    monkeypatch.setattr(runtime.environments, 'run', fake_run)
    await rt.kill('kid')
    [entry] = history.entries()
    assert (entry['name'], entry['kind'], entry['parent_uid'], entry['started_at']) == ('kid', 'worker', runtime.store.ensure_uid('pm'), 50)
    assert entry['prs'] == [{'ref': 'acme/x#7', 'state': 'merged'}]
    assert (entry['work_item']['key'], entry['epic']) == ('acme/x#4', epic)
    assert (Path(runtime.store.sessions_root()) / '.archive' / entry['archive']).is_dir()

    monkeypatch.setattr(history, 'record', lambda e: (_ for _ in ()).throw(OSError('disk full')))
    await rt.kill('pm')  # a failed index write never stops the kill
    assert 'pm' not in rt.sessions and not os.path.isdir(runtime.store.session_dir('pm'))


def test_environment_path_is_validated(tmp_path):
    f = tmp_path / 'e.yaml'
    for bad in ('"/opt/homebrew/bin"', '["relative/bin"]', '["/a:/b"]', '[1]'):
        f.write_text('environments:\n  s:\n    type: ssh\n    host: h\n    path: %s\n' % bad)
        with pytest.raises(ValueError, match='path'):
            environments.load(str(f))
    f.write_text('environments:\n  mac:\n    type: ssh\n    host: mac\n    path: [/opt/homebrew/bin, /usr/local/bin]\n')
    assert environments.load(str(f))['mac']['path'] == ['/opt/homebrew/bin', '/usr/local/bin']


def test_environment_path_prefixes_the_target_path(tmp_path):
    import subprocess
    odd = tmp_path / '$(touch pwned)'
    odd.mkdir()
    config = {'type': 'ssh', 'host': 'h', 'path': [str(odd), '/opt/homebrew/bin']}
    out = subprocess.run(environments.with_path(config, ['sh', '-c', 'printf %s "$PATH"']),
                         cwd=tmp_path, capture_output=True, text=True, check=True).stdout
    assert out.startswith(f'{odd}:/opt/homebrew/bin:')
    assert not (tmp_path / 'pwned').exists()
    assert environments.with_path({'type': 'ssh', 'host': 'h'}, ['true']) == ['true']
    helper = environments.helper_command(config, 'rpc')
    assert helper[-2:] == ['devbox', 'rpc'] and helper[4] == f'{odd}:/opt/homebrew/bin'


class _KillFailsRemote:
    """A connected remote whose kill call fails; DURING runs first, while the kill is still waiting."""
    features = frozenset()

    def __init__(self, during=None):
        self.during = during

    async def call(self, data, timeout=15):
        if data['operation'] == 'kill' and self.during:
            await self.during()
        raise RuntimeError('Target did not answer %s within 15s' % data['operation'])

    async def close(self):
        pass


def _family_runtime(state, target):
    """A runtime where `pm`, on TARGET, is a child of `wm` and the parent of `kid`."""
    rt = runtime.Runtime()
    for port, name in enumerate(('wm', 'pm', 'kid'), 7690):
        rt.sessions[name] = {'name': name, 'port': port, 'connection': 'connected', 'environment': target,
                             'target': {'type': target}, 'cwd': str(state), 'started_at': 1}
        runtime.store.update_meta(name, {})
    runtime.store.set_parent('pm', 'wm')
    runtime.store.set_parent('kid', 'pm')
    return rt


def _assert_fully_killed(rt):
    folder = Path(runtime.store.session_dir('pm'))
    assert 'pm' not in rt.sessions and 'pm' not in json.loads(rt.path.read_text())
    assert not folder.exists() and list((folder.parent / '.archive').glob('pm-*'))
    assert runtime.store.children('wm') == ['kid']


@pytest.mark.asyncio
@pytest.mark.parametrize('failure', [asyncio.TimeoutError(), OSError('no zellij'), RuntimeError('server is stuck')])
async def test_kill_finishes_when_the_local_zellij_delete_fails(state, monkeypatch, capsys, failure):
    rt = _family_runtime(state, 'local')
    monkeypatch.setattr(runtime.environments, 'run', AsyncMock(side_effect=failure))
    await rt.kill('pm')
    _assert_fully_killed(rt)
    assert 'Zellij session of pm may still be running' in capsys.readouterr().out


@pytest.mark.asyncio
async def test_kill_of_a_session_with_no_zellij_session_is_quiet(state, monkeypatch, capsys):
    rt = _family_runtime(state, 'local')
    monkeypatch.setattr(runtime.environments, 'run',
                        AsyncMock(side_effect=RuntimeError('Session: "pm" not found.\n')))
    await rt.kill('pm')
    _assert_fully_killed(rt)
    assert 'may still be running' not in capsys.readouterr().out


@pytest.mark.asyncio
async def test_cancelling_a_kill_is_not_swallowed(state, monkeypatch):
    rt = _family_runtime(state, 'local')
    monkeypatch.setattr(runtime.environments, 'run', AsyncMock(side_effect=asyncio.CancelledError()))
    with pytest.raises(asyncio.CancelledError):
        await rt.kill('pm')
    assert 'pm' in rt.sessions and not rt.killing


@pytest.mark.asyncio
async def test_kill_finishes_when_the_connected_remote_kill_fails(state, capsys):
    rt = _family_runtime(state, 'remote')
    rt.remotes['pm'] = _KillFailsRemote()
    await rt.kill('pm')
    _assert_fully_killed(rt)
    assert 'pm' not in rt.remotes
    assert 'Zellij session of pm may still be running' in capsys.readouterr().out


@pytest.mark.asyncio
async def test_a_relay_failure_during_a_kill_does_not_reattach_the_session(state):
    rt = _family_runtime(state, 'remote')
    restores = []

    async def poll_fails():
        await rt._poll_remote('pm', remote)
        rt.reattach('pm')
        restores.extend(rt._restore_tasks)
        for task in rt._restore_tasks.values():
            task.cancel()

    remote = rt.remotes['pm'] = _KillFailsRemote(during=poll_fails)
    await rt.kill('pm')
    _assert_fully_killed(rt)
    assert restores == [] and not rt.killing
