"""PM workspace user actions: spawn with a parent, scratch shells."""
import asyncio
import sys
from pathlib import Path

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.agents import agent_state
from devbox.store import devbox_store as store
from devbox.store import events
from devbox.runtime import runtime
from devbox.gateway import server


@pytest_asyncio.fixture
async def client(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    monkeypatch.setenv('DEVBOX_CONFIG', str(tmp_path / 'config.toml'))
    # The socket test below binds it; the default /tmp path would leave a dead socket that
    # sends a workers pod's CLI to it instead of the helper relay.
    monkeypatch.setenv('DEVBOX_SOCKET', str(tmp_path / 'control.sock'))
    rt = runtime.Runtime()
    rt.sessions['pm'] = {'name': 'pm', 'port': 7690, 'connection': 'connected', 'environment': 'local',
                         'target': {'type': 'local'}, 'cwd': str(tmp_path), 'started_at': 1}
    calls = []

    async def spawn(parent, args):
        calls.append((parent, args))
        if args.get('name') == 'boom':
            raise ValueError('pm already has 5 child sessions')
        name = args.get('name') or 'pm-c1'
        rt.sessions[name] = {**rt.sessions['pm'], 'name': name, 'port': 7691}
        if parent:
            store.update_meta(name, {'parent': parent})
        return {'name': name, 'url': 'u', 'parent': parent, 'cwd': '/', 'environment': 'local'}
    rt.spawn = spawn
    app = server.create_app(rt)
    async with TestClient(TestServer(app), headers={'Authorization': 'Bearer ' + app['token']}) as http:
        http.origin = {'Origin': 'http://%s:%s' % (http.server.host, http.server.port)}
        http.calls = calls
        yield http, rt


@pytest.mark.asyncio
async def test_spawn_with_a_parent_is_dashboard_only_and_audited(client):
    http, rt = client
    body = {'parent': 'pm', 'name': 'kid', 'agent': 'codex', 'prompt': 'do the thing', 'pane': '3'}
    assert (await http.post('/api/spawn', json=body)).status == 403  # no Origin: not a browser
    assert not http.calls
    res = await http.post('/api/spawn', json=body, headers=http.origin)
    assert res.status == 200 and (await res.json())['parent'] == 'pm'
    assert http.calls == [('pm', {'name': 'kid', 'agent': 'codex', 'prompt': 'do the thing'})]
    for session in ('pm', 'kid'):
        [event] = events.read(session, 'user_action')
        assert (event['action'], event['target'], event['actor'], event['result']) == ('spawn', 'kid', 'user', 'delivered')
        assert event['text'] == 'do the thing' and event['choice'] == 'codex' and event['viewer'] == 'token'


@pytest.mark.asyncio
async def test_a_refused_spawn_is_audited_and_unknown_parents_are_refused(client):
    http, rt = client
    res = await http.post('/api/spawn', json={'parent': 'pm', 'name': 'boom'}, headers=http.origin)
    assert res.status == 400
    [event] = events.read('pm', 'user_action')
    assert event['result'].startswith('failed:') and 'child sessions' in event['result']
    assert (await http.post('/api/spawn', json={'parent': 'nobody'}, headers=http.origin)).status == 400


@pytest.mark.asyncio
async def test_spawn_without_a_parent_is_unchanged(client):
    http, rt = client
    assert (await http.post('/api/spawn', json={'name': 'top'})).status == 200  # agents spawn top-level too
    assert http.calls == [(None, {'name': 'top'})]
    assert events.read('pm', 'user_action') == []


@pytest.mark.asyncio
async def test_shell_actions_are_dashboard_only(client):
    http, rt = client
    assert (await http.post('/api/sessions/pm/shell', json={})).status == 403


@pytest.mark.asyncio
async def test_shells_are_not_children(client, monkeypatch):
    http, rt = client

    async def ensure(name, env, cwd, restoring=False):
        rt.sessions[name] = {**rt.sessions['pm'], 'name': name, 'port': 7692 + len(rt.sessions)}
        return rt.sessions[name]
    monkeypatch.setattr(rt, 'ensure', ensure)

    async def sync(name):
        pass
    monkeypatch.setattr(rt, 'sync_meta', sync)
    first = await (await http.post('/api/sessions/pm/shell', json={}, headers=http.origin)).json()
    second = await (await http.post('/api/sessions/pm/shell', json={}, headers=http.origin)).json()
    assert (first['name'], second['name']) == ('pm-sh1', 'pm-sh2')
    assert store.read_meta('pm-sh1')['kind'] == 'shell' and store.read_meta('pm-sh1')['parent'] == 'pm'
    assert store.children('pm') == [] and store.shells('pm') == ['pm-sh1', 'pm-sh2']
    rt._check_spawn_limit('pm')  # shells never count against the spawn limit
    assert rt._finished_children('pm') == [] and rt._descendants('pm') == set()
    [event, _] = events.read('pm', 'user_action')[:2]
    assert event['action'] == 'shell_open' and event['target'] == 'pm-sh1'
    # kind is set at creation only
    res = await http.patch('/api/sessions/pm-sh1/meta', json={'kind': ''}, headers=http.origin)
    assert res.status == 400


@pytest.mark.asyncio
async def test_killing_a_pm_ends_its_shells(client, monkeypatch):
    http, rt = client
    store.update_meta('pm', {'title': 't'})
    for n in ('pm-sh1', 'pm-sh2'):
        rt.sessions[n] = {**rt.sessions['pm'], 'name': n}
        store.update_meta(n, {'parent': 'pm', 'kind': 'shell'})
    ended = []

    async def disconnect(name):
        ended.append(name)
    monkeypatch.setattr(rt, 'disconnect', disconnect)

    async def run(cmd, *a, **k):
        return ''
    monkeypatch.setattr(runtime.environments, 'run', run)
    await rt.kill('pm')
    assert ended == ['pm-sh1', 'pm-sh2', 'pm'] and not rt.sessions
    assert events.read('pm', 'child_ended') == []  # a shell is not a child


@pytest.mark.asyncio
async def test_typing_lease_routes_audit_once_per_holder_and_let_a_second_holder_in(client):
    http, rt = client
    for name in ('pm', 'kid'):
        store.ensure_uid(name, create=True)
    rt.sessions['kid'] = {**rt.sessions['pm'], 'name': 'kid', 'port': 7691}
    post = lambda path, body, **kw: http.post('/api/sessions/kid/' + path, json=body, **kw)
    assert (await post('typing', {'holder': 'a'})).status == 403  # not from an agent
    res = await post('typing', {'holder': 'a', 'via': 'pm'}, headers=http.origin)
    assert res.status == 200 and store.typing_holders('kid') == ['a']
    assert (await post('typing', {'holder': 'a', 'via': 'pm'}, headers=http.origin)).status == 200  # a renewal
    for session in ('kid', 'pm'):  # one audit event per burst, in the child's and the PM's log
        [event] = events.read(session, 'user_action')
        assert (event['action'], event['target'], event['result']) == ('terminal_input', 'kid', 'delivered')
    assert (await post('typing', {'holder': 'b'}, headers=http.origin)).status == 200  # another tab types too
    assert store.typing_holders('kid') == ['a', 'b'] and len(events.read('kid', 'user_action')) == 2
    assert (await (await post('typing/release', {'holder': 'c'}, headers=http.origin)).json()) == {'released': False}
    assert (await (await post('typing/release', {'holder': 'a'}, headers=http.origin)).json()) == {'released': True}
    assert store.typing_holders('kid') == ['b']
    assert (await (await post('typing/release', {'holder': 'b'}, headers=http.origin)).json()) == {'released': True}
    assert store.typing_held('kid') is None


@pytest.mark.asyncio
async def test_message_route_sends_as_user_and_audits(client, monkeypatch):
    http, rt = client
    from devbox.messaging import messages
    rt.sessions['c1'] = {**rt.sessions['pm'], 'name': 'c1'}
    rt.sessions['c2'] = {**rt.sessions['pm'], 'name': 'c2'}
    store.update_meta('c1', {'parent': 'pm'})
    store.update_meta('c2', {'parent': 'pm'})
    monkeypatch.setattr(agent_state, 'session_status', lambda n: {'state': 'idle', 'agents': []})
    body = {'to': 'children', 'kind': 'review', 'body': 'hello all'}
    denied = await http.post('/api/sessions/pm/messages', json=body)
    assert denied.status == 403
    ok = await http.post('/api/sessions/pm/messages', json=body, headers=http.origin)
    assert ok.status == 200 and len((await ok.json())['delivered']) == 2
    assert messages.inbox('c1')[0]['from']['session'] == 'user'
    assert [e['action'] for e in events.read('c1', 'user_action')] == ['message']
    thread = await (await http.get('/api/sessions/pm/messages?with=c1')).json()
    assert [m['body'] for m in thread['messages']] == ['hello all']  # the user's message to c1 is in the thread
    to_pm = await http.post('/api/sessions/pm/messages', json={'kind': 'update', 'body': 'x'}, headers=http.origin)
    assert to_pm.status == 200
    assert (await http.post('/api/sessions/nope/messages', json=body, headers=http.origin)).status == 404
    assert (await http.get('/api/sessions/pm/messages?with=user')).status == 200


@pytest.mark.asyncio
async def test_message_edges_are_the_live_pairs_for_the_dashboard_only(client):
    http, rt = client
    from devbox.store import message_edges
    rt.sessions['c1'] = {**rt.sessions['pm'], 'name': 'c1'}
    pm, child = store.ensure_uid('pm', create=True), store.ensure_uid('c1', create=True)
    message_edges.record(pm, child, lambda: [pm, child])
    message_edges.record(pm, 'ended', lambda: [pm, child])
    res = await http.get('/api/messages/edges')
    assert res.status == 200
    assert [(e['from_uid'], e['to_uid'], e['count']) for e in (await res.json())['edges']] == [(pm, child, 1)]
    import aiohttp
    from aiohttp import web
    app = http.server.app
    site = web.UnixSite(http.server.runner, app['socket'])
    await site.start()
    try:
        async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=app['socket'])) as unix:
            async with unix.get('http://devbox/api/messages/edges') as r:
                assert r.status == 403  # an agent may not read who messaged whom
    finally:
        await site.stop()


@pytest.mark.asyncio
async def test_pm_thread_holds_gateway_notices_and_ended_children_keep_theirs(client):
    http, rt = client
    from devbox.messaging import messages
    rt.sessions['c1'] = {**rt.sessions['pm'], 'name': 'c1'}
    messages.deliver('pm', {'session': 'c1'}, None, 'done', 'c1 finished')
    messages.deliver('pm', {'session': 'devbox'}, None, 'update', 'finished: c1 (rolled up)')
    messages.deliver('pm', {'session': 'github'}, None, 'github', 'PR merged')
    del rt.sessions['c1']  # the PM ended the child
    pm_thread = await (await http.get('/api/sessions/pm/messages?with=user')).json()
    assert [m['from']['session'] for m in pm_thread['messages']] == ['devbox', 'github']
    ended = await http.get('/api/sessions/pm/messages?with=c1')
    assert ended.status == 200 and [m['body'] for m in (await ended.json())['messages']] == ['c1 finished']
    assert (await http.get('/api/sessions/pm/messages?with=nobody')).status == 404
    listed = await (await http.get('/api/sessions/pm/messages?threads=1')).json()
    assert [(t['name'], t['live'], t['unread']) for t in listed['threads']] == [('c1', False, 1)]
    rt.sessions['sib'] = {**rt.sessions['pm'], 'name': 'sib'}  # a live session outside the PM's tree
    messages.deliver('pm', {'session': 'sib'}, None, 'update', 'hi from a sibling')
    listed = await (await http.get('/api/sessions/pm/messages?threads=1')).json()
    assert {t['name']: t['live'] for t in listed['threads']} == {'c1': False, 'sib': True}


@pytest.mark.asyncio
async def test_merge_policy_is_set_only_from_the_dashboard_and_audited(client):
    import aiohttp
    from aiohttp import web
    from devbox.cli import mcp_server
    http, rt = client
    assert store.read_meta('pm')['merge_policy'] == 'off'
    path = '/api/sessions/pm/merge-policy'
    assert (await http.post(path, json={'policy': 'merge-when-ready'})).status == 403  # no Origin
    assert (await http.post(path, json={'policy': 'yolo'}, headers=http.origin)).status == 400
    # the generic meta route, which agents reach over the socket, never sets it
    assert (await http.patch('/api/sessions/pm/meta', json={'merge_policy': 'auto-merge'})).status == 400
    app = http.server.app
    site = web.UnixSite(http.server.runner, app['socket'])
    await site.start()
    try:
        async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=app['socket'])) as unix:
            async with unix.post('http://devbox' + path, json={'policy': 'auto-merge'},
                                 headers={'Origin': 'http://devbox'}) as r:
                assert r.status == 403
    finally:
        await site.stop()
    # nor the relay (socket operations and remote requests) or MCP
    assert [op for op in rt.OPERATIONS if 'merge' in op] == ['merge-ok']  # a PM's OK, never the policy or a merge
    assert [tool for tool in mcp_server.tool_table() if 'merge' in tool] == ['merge_ok']
    with pytest.raises(ValueError, match='Unknown operation'):
        await rt.operation('pm', 'merge-policy', {'policy': 'auto-merge'})
    assert store.read_meta('pm')['merge_policy'] == 'off' and events.read('pm', 'user_action') == []
    res = await http.post(path, json={'policy': 'merge-when-ready'}, headers=http.origin)
    assert res.status == 200 and (await res.json()) == {'merge_policy': 'merge-when-ready'}
    assert store.read_meta('pm')['merge_policy'] == 'merge-when-ready'
    [event] = events.read('pm', 'user_action')
    assert (event['action'], event['choice'], event['text'], event['actor'], event['result']) == (
        'merge_policy', 'merge-when-ready', 'was off', 'user', 'delivered')


@pytest.mark.asyncio
async def test_typing_route_does_not_block_the_event_loop_on_the_session_lock(client):
    import threading
    http, rt = client
    rt.sessions['kid'] = {**rt.sessions['pm'], 'name': 'kid', 'port': 7691}
    held, release = threading.Event(), threading.Event()

    def hold():
        with store._locked('kid'):
            held.set()
            release.wait(5)

    holder = threading.Thread(target=hold)
    holder.start()
    assert await asyncio.to_thread(held.wait, 5)
    try:
        req = asyncio.ensure_future(http.post('/api/sessions/kid/typing', json={'holder': 'a', 'via': 'pm'}, headers=http.origin))
        ticks = 0
        for _ in range(5):  # the loop keeps turning while the handler waits on the flock
            await asyncio.sleep(0.02)
            ticks += 1
        assert ticks == 5 and not req.done()
    finally:
        release.set()
        holder.join()
    assert (await req).status == 200


@pytest.mark.asyncio
async def test_work_route_sets_title_work_item_and_prs_and_rejects_bad_input(client, monkeypatch):
    http, rt = client

    async def sync(name):
        pass
    monkeypatch.setattr(rt, 'sync_meta', sync)
    res = await http.post('/api/sessions/pm/work', json={'title': 'Billing', 'issue': 'acme/web#9', 'add_pr': ['acme/web#12']},
                          headers=http.origin)
    body = await res.json()
    assert res.status == 200 and body['title'] == 'Billing' and body['prs'] == ['acme/web#12']
    assert body['work_item']['key'] == 'acme/web#9'
    assert store.read_meta('pm')['prs'] == ['acme/web#12']
    res = await http.post('/api/sessions/pm/work', json={'issue': 'not an issue'}, headers=http.origin)
    assert res.status == 400
    res = await http.post('/api/sessions/pm/work', json={'remove_pr': ['acme/web#12'], 'issue': ''}, headers=http.origin)
    assert (await res.json())['prs'] == [] and store.read_meta('pm')['work_item'] == {}
    for body in ({'add_pr': [123]}, {'add_pr': 'acme/web#1'}, {'remove_pr': [None]}, {'title': 5}, {'issue': 9}):
        assert (await http.post('/api/sessions/pm/work', json=body, headers=http.origin)).status == 400
