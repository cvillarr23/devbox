"""Widget state over HTTP (the dashboard), the `widget` operation (agents, local and relayed) and the CLI."""
import asyncio
import io
import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import aiohttp
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.cli import cli
from devbox.store import devbox_store as store
from devbox.messaging import message_router
from devbox.messaging import messages
from devbox.runtime import runtime
from devbox.gateway import server
from devbox.messaging import widgets


def _local(name, cwd):
    return {'name': name, 'port': 7697, 'connection': 'stopped', 'environment': 'local',
            'target': {'type': 'local'}, 'cwd': cwd, 'started_at': 123}


@pytest_asyncio.fixture
async def dashboard(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    monkeypatch.setenv('DEVBOX_SOCKET', str(tmp_path / 'control.sock'))
    rt = runtime.Runtime()
    for name in ('pm', 'worker', 'other'):
        rt.sessions[name] = _local(name, str(tmp_path))
    rt.ensure = AsyncMock(side_effect=AssertionError('no terminals here'))
    rt.save()
    store.set_parent('worker', 'pm:0')
    app = server.create_app(rt)
    async with TestClient(TestServer(app), headers={'Authorization': 'Bearer ' + app['token']}) as client:
        yield client, rt


async def _json(response, status=200):
    assert response.status == status, await response.text()
    return await response.json()


@pytest.mark.asyncio
async def test_dashboard_patches_and_reads_as_the_user(dashboard):
    client, _ = dashboard
    added = await _json(await client.patch('/api/sessions/worker/widgets/needs',
                                           json={'ops': [{'op': 'add', 'fields': {'text': 'Check it', 'kind': 'check'}}]}))
    assert added['items'][0]['added_by'] == {'session': 'user'}
    doc = await _json(await client.get('/api/sessions/worker/widgets/needs'))
    assert doc['rev'] == 1 and doc['items'][0]['text'] == 'Check it'
    listing = await _json(await client.get('/api/sessions/worker/widgets'))
    assert listing['widgets']['needs']['rev'] == 1


@pytest.mark.asyncio
async def test_a_stale_item_write_is_409_with_the_current_item(dashboard):
    client, _ = dashboard
    await client.patch('/api/sessions/worker/widgets/needs', json={'ops': [{'op': 'add', 'fields': {'text': 'a'}}]})
    tick = {'ops': [{'op': 'update', 'id': 'n1', 'base_v': 1, 'fields': {'state': 'done'}}]}
    await _json(await client.patch('/api/sessions/worker/widgets/needs', json=tick))
    conflict = await _json(await client.patch('/api/sessions/worker/widgets/needs', json=tick), 409)
    assert conflict['id'] == 'n1' and conflict['item']['v'] == 2 and conflict['item']['state'] == 'done'


@pytest.mark.asyncio
async def test_put_replaces_items_with_a_rev_check_and_notes_with_a_version_check(dashboard):
    client, _ = dashboard
    put = await _json(await client.put('/api/sessions/worker/widgets/todo', json={'items': [{'text': 'a'}], 'base_rev': 0}))
    assert put['rev'] == 1
    stale = await _json(await client.put('/api/sessions/worker/widgets/todo', json={'items': [], 'base_rev': 0}), 409)
    assert stale['rev'] == 1 and stale['items'][0]['text'] == 'a'
    notes = await _json(await client.get('/api/sessions/worker/widgets/notes'))
    await _json(await client.put('/api/sessions/worker/widgets/notes', json={'content': 'x', 'base_version': notes['version']}))
    await _json(await client.put('/api/sessions/worker/widgets/notes', json={'content': 'y', 'base_version': notes['version']}), 409)
    assert store.read_notes('worker')[0] == 'x'


@pytest.mark.asyncio
async def test_bad_requests_are_400_and_unknown_sessions_404(dashboard):
    client, _ = dashboard
    await _json(await client.get('/api/sessions/worker/widgets/nope'), 400)
    await _json(await client.patch('/api/sessions/worker/widgets/needs', json={'ops': [{'op': 'add', 'fields': {}}]}), 400)
    await _json(await client.get('/api/sessions/worker/widgets/journal?limit=x'), 400)
    assert (await client.get('/api/sessions/ghost/widgets/needs')).status == 404


@pytest.mark.asyncio
async def test_the_operation_writes_as_the_calling_agent(dashboard):
    _, rt = dashboard
    result = await rt.operation('worker', 'widget', {'action': 'patch', 'widget': 'todo', 'pane': '0',
                                                     'ops': [{'op': 'add', 'fields': {'text': 'plan'}}]})
    assert result['items'][0]['added_by'] == {'session': 'worker', 'pane': '0', 'uid': store.ensure_uid('worker')}
    got = await rt.operation('worker', 'widget', {'action': 'get', 'widget': 'todo'})
    assert got['items'][0]['text'] == 'plan'
    assert 'needs' in (await rt.operation('worker', 'widget', {'action': 'list'}))['widgets']


@pytest.mark.asyncio
async def test_an_ancestor_reaches_a_descendant_but_not_the_other_way(dashboard):
    _, rt = dashboard
    await rt.operation('pm', 'widget', {'action': 'patch', 'widget': 'needs', 'session': 'worker',
                                        'ops': [{'op': 'add', 'fields': {'text': 'from the PM'}}]})
    assert store.ancestors('worker') == ['pm']
    with pytest.raises(Exception, match='its own widgets and its descendants'):
        await rt.operation('worker', 'widget', {'action': 'get', 'widget': 'needs', 'session': 'pm'})
    with pytest.raises(Exception, match='neither'):
        await rt.operation('other', 'widget', {'action': 'get', 'widget': 'needs', 'session': 'worker'})
    with pytest.raises(ValueError, match='Unknown session'):
        await rt.operation('pm', 'widget', {'action': 'get', 'widget': 'needs', 'session': 'ghost'})


@pytest.mark.asyncio
async def test_a_refused_agent_request_is_403_on_the_control_route(dashboard):
    client, _ = dashboard
    body = {'action': 'get', 'widget': 'needs', 'session': 'pm'}
    denied = await _json(await client.post('/api/sessions/worker/widget', json=body), 403)
    assert 'descendants' in denied['error']


@pytest.mark.asyncio
async def test_agents_on_the_unix_socket_read_but_never_write_through_the_rest_route(dashboard):
    client, _ = dashboard
    socket = client.server.app['socket']
    site = web.UnixSite(client.server.runner, socket)
    await site.start()
    try:
        async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=socket)) as unix:
            async with unix.get('http://devbox/api/sessions/pm/widgets/needs') as r:
                assert r.status == 200
            add = {'ops': [{'op': 'add', 'fields': {'text': 'as the PM'}}]}
            async with unix.patch('http://devbox/api/sessions/pm/widgets/needs', json=add) as r:
                assert r.status == 403 and 'devbox widget' in (await r.json())['error']
            async with unix.put('http://devbox/api/sessions/pm/widgets/todo', json={'items': [], 'base_rev': 0}) as r:
                assert r.status == 403
            async with unix.put('http://devbox/api/sessions/pm/widgets/notes', json={'content': 'x', 'base_version': ''}) as r:
                assert r.status == 403
    finally:
        await site.stop()
    assert (await _json(await client.get('/api/sessions/pm/widgets/needs')))['rev'] == 0


@pytest.mark.asyncio
async def test_a_relayed_request_runs_the_same_operation(dashboard):
    _, rt = dashboard
    await rt._relay('worker', {'id': 'r1', 'operation': 'widget',
                               'args': {'action': 'patch', 'widget': 'needs',
                                        'ops': [{'op': 'add', 'fields': {'text': 'remote ask'}}]}})
    assert rt.responses['worker']['r1']['items'][0]['text'] == 'remote ask'
    await rt._relay('worker', {'id': 'r2', 'operation': 'widget', 'args': {'action': 'get', 'widget': 'needs', 'session': 'pm'}})
    assert 'descendants' in rt.responses['worker']['r2']['error']


# --- CLI ---------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_subtree_read_over_http_and_the_operation(dashboard):
    client, rt = dashboard
    for name in ('pm', 'worker', 'other'):
        await rt.operation(name, 'widget', {'action': 'patch', 'widget': 'needs',
                                            'ops': [{'op': 'add', 'fields': {'text': 'ask of ' + name}}]})
    doc = await _json(await client.get('/api/sessions/pm/widgets/needs?scope=subtree'))
    assert [(i['session'], i['depth']) for i in doc['items']] == [('pm', 0), ('worker', 1)]
    assert doc['revs'] == {'pm': 1, 'worker': 1}
    got = await rt.operation('pm', 'widget', {'action': 'get', 'widget': 'needs', 'scope': 'subtree'})
    assert got['items'] == doc['items']
    await _json(await client.get('/api/sessions/pm/widgets/notes?scope=subtree'), 400)
    await _json(await client.get('/api/sessions/pm/widgets/needs?scope=everything'), 400)
    with pytest.raises(Exception, match='neither'):
        await rt.operation('worker', 'widget', {'action': 'get', 'widget': 'needs', 'session': 'pm', 'scope': 'subtree'})


async def _inbox(rt, name):
    """NAME's messages, once the background widget notices are sent."""
    await asyncio.gather(*rt._notice_tasks)
    return [(m['from']['session'], m['to']['pane'], m['kind'], m['body']) for m in messages.inbox(name)]


@pytest.mark.asyncio
async def test_a_tick_by_the_user_or_an_ancestor_tells_the_adder(dashboard):
    client, rt = dashboard
    await rt.operation('worker', 'widget', {'action': 'patch', 'widget': 'needs', 'pane': '0',
                                            'ops': [{'op': 'add', 'fields': {'text': 'Put the key in'}}]})
    tick = {'ops': [{'op': 'update', 'id': 'n1', 'fields': {'state': 'done'}}]}
    await _json(await client.patch('/api/sessions/worker/widgets/needs', json=tick))
    assert await _inbox(rt, 'worker') == [('user', '0', 'update',
                                           'needs n1 on worker: "Put the key in" was changed (state: done) by the user')]
    await rt.operation('pm', 'widget', {'action': 'patch', 'widget': 'needs', 'session': 'worker', 'pane': '1',
                                        'ops': [{'op': 'remove', 'id': 'n1'}]})
    assert (await _inbox(rt, 'worker'))[-1] == ('pm', '0', 'update', 'needs n1 on worker: "Put the key in" was removed by pm:1')


@pytest.mark.asyncio
async def test_no_notice_for_your_own_write_a_todo_or_an_ended_adder(dashboard):
    client, rt = dashboard
    await rt.operation('worker', 'widget', {'action': 'patch', 'widget': 'needs', 'pane': '0',
                                            'ops': [{'op': 'add', 'fields': {'text': 'mine'}}]})
    await rt.operation('worker', 'widget', {'action': 'patch', 'widget': 'needs', 'pane': '0',
                                            'ops': [{'op': 'update', 'id': 'n1', 'fields': {'state': 'done'}}]})
    await rt.operation('worker', 'widget', {'action': 'patch', 'widget': 'todo', 'pane': '0',
                                            'ops': [{'op': 'add', 'fields': {'text': 'plan'}}]})
    await client.patch('/api/sessions/worker/widgets/todo', json={'ops': [{'op': 'remove', 'id': 't1'}]})
    await rt.operation('pm', 'widget', {'action': 'patch', 'widget': 'needs', 'session': 'worker',
                                        'ops': [{'op': 'add', 'fields': {'text': 'from a PM that ends'}}]})
    rt.sessions.pop('pm')
    await client.patch('/api/sessions/worker/widgets/needs', json={'ops': [{'op': 'remove', 'id': 'n2'}]})
    assert await _inbox(rt, 'worker') == [] and await _inbox(rt, 'pm') == []


@pytest.mark.asyncio
async def test_one_write_sends_each_adder_one_notice_and_a_repeat_tick_none(dashboard):
    client, rt = dashboard
    await rt.operation('worker', 'widget', {'action': 'patch', 'widget': 'needs', 'pane': '0', 'ops': [
        {'op': 'add', 'fields': {'text': 'a'}}, {'op': 'add', 'fields': {'text': 'b'}}]})
    tick = {'ops': [{'op': 'update', 'id': 'n1', 'fields': {'state': 'done'}}]}
    await client.patch('/api/sessions/worker/widgets/needs', json=tick)
    repeated = await _json(await client.patch('/api/sessions/worker/widgets/needs', json=tick))
    assert repeated['changes'] == []
    await client.patch('/api/sessions/worker/widgets/needs', json={'ops': [{'op': 'remove', 'id': 'n1'}, {'op': 'remove', 'id': 'n2'}]})
    bodies = [m[3] for m in await _inbox(rt, 'worker')]
    assert len(bodies) == 2 and bodies[1] == ('needs n1 on worker: "a" was removed by the user\n'
                                              'needs n2 on worker: "b" was removed by the user')


@pytest.mark.asyncio
async def test_a_later_session_with_the_adders_name_is_not_told(dashboard):
    client, rt = dashboard
    await rt.operation('worker', 'widget', {'action': 'patch', 'widget': 'needs', 'pane': '0',
                                            'ops': [{'op': 'add', 'fields': {'text': 'the first worker\'s'}}]})
    store.update_meta('worker', {'uid': 'a-later-session'})
    await client.patch('/api/sessions/worker/widgets/needs', json={'ops': [{'op': 'remove', 'id': 'n1'}]})
    assert await _inbox(rt, 'worker') == []


@pytest.mark.asyncio
async def test_a_slow_notice_does_not_hold_up_the_write(dashboard, monkeypatch):
    client, rt = dashboard
    await rt.operation('worker', 'widget', {'action': 'patch', 'widget': 'needs', 'pane': '0',
                                            'ops': [{'op': 'add', 'fields': {'text': 'a'}}]})
    release = asyncio.Event()

    async def slow(*args):
        await release.wait()
    monkeypatch.setattr(message_router, '_route', slow)
    monkeypatch.setattr(message_router, 'send_as_user', slow)
    done = await asyncio.wait_for(client.patch('/api/sessions/worker/widgets/needs',
                                               json={'ops': [{'op': 'remove', 'id': 'n1'}]}), 2)
    assert done.status == 200 and rt._notice_tasks
    release.set()
    await asyncio.gather(*rt._notice_tasks)


@pytest.mark.asyncio
async def test_a_failed_notice_never_fails_the_write(dashboard, monkeypatch, capsys):
    client, rt = dashboard
    await rt.operation('worker', 'widget', {'action': 'patch', 'widget': 'needs', 'pane': '0',
                                            'ops': [{'op': 'add', 'fields': {'text': 'a'}}]})
    monkeypatch.setattr(message_router, '_route', AsyncMock(side_effect=OSError('inbox gone')))
    done = await _json(await client.patch('/api/sessions/worker/widgets/needs',
                                          json={'ops': [{'op': 'update', 'id': 'n1', 'fields': {'state': 'done'}}]}))
    assert done['items'][0]['state'] == 'done'
    await asyncio.gather(*rt._notice_tasks)
    assert 'could not tell worker: inbox gone' in capsys.readouterr().out


@pytest.mark.asyncio
async def test_kill_hands_open_needs_up_to_the_nearest_live_ancestor(dashboard, monkeypatch):
    _, rt = dashboard
    monkeypatch.setattr(runtime.environments, 'run', AsyncMock())
    await rt.operation('worker', 'widget', {'action': 'patch', 'widget': 'needs', 'pane': '0',
                                            'ops': [{'op': 'add', 'fields': {'text': 'still open'}}]})
    await rt.kill('worker')
    handed = widgets.read('pm', 'needs')['items']
    assert [(i['text'], i['handed_from']['session']) for i in handed] == [('still open', 'worker')]
    archive = widgets.read('pm', 'journal')['items'][-1]['text'].rpartition(' ')[2]
    assert Path(archive, 'widgets', 'needs.json').exists()


@pytest.mark.asyncio
async def test_a_failing_hand_up_never_stops_the_kill(dashboard, monkeypatch, capsys):
    _, rt = dashboard
    monkeypatch.setattr(runtime.environments, 'run', AsyncMock())
    monkeypatch.setattr(store, 'ancestors', lambda name: (_ for _ in ()).throw(ValueError('bad parent meta')))
    await rt.kill('worker')
    assert 'worker' not in rt.sessions and not Path(store.session_dir('worker')).exists()
    assert 'Could not hand worker widgets up: bad parent meta' in capsys.readouterr().out


def test_reading_the_typing_lease_of_an_ended_session_does_not_bring_its_folder_back(dashboard):
    """The status hub reads every session in its snapshot, so a read can land just after a kill renamed the folder."""
    assert store.typing_holders('gone') == [] and store.typing_held('gone') is None
    assert not Path(store.session_dir('gone')).exists()


@pytest.mark.asyncio
async def test_the_tree_carries_widget_counters(dashboard):
    _, rt = dashboard
    await rt.operation('worker', 'widget', {'action': 'patch', 'widget': 'todo', 'ops': [
        {'op': 'add', 'fields': {'text': 'a', 'state': 'done'}}, {'op': 'add', 'fields': {'text': 'b', 'state': 'blocked'}}]})
    await rt.operation('worker', 'widget', {'action': 'patch', 'widget': 'needs',
                                            'ops': [{'op': 'add', 'fields': {'text': 'n'}}]})
    await rt.hub.tick()
    node = rt.hub.tree('pm')['nodes']['worker']
    assert (node['needs_open'], node['todo'], node['blockers']) == (1, {'done': 1, 'total': 2}, 1)
    assert node['widget_revs']['todo'] == 1 and node['widget_revs']['needs'] == 1


@pytest.fixture
def invoked(monkeypatch):
    calls = []
    monkeypatch.setattr(cli, 'current_session', lambda explicit=None: {'session': 'worker', 'pane': '3'})
    monkeypatch.setattr(cli, 'invoke', lambda session, op, args: calls.append((session, op, args)) or {'ok': True})
    return calls


def run_cli(monkeypatch, *argv, stdin=''):
    monkeypatch.setattr(sys, 'argv', ['cli.py', 'devbox', *argv])
    monkeypatch.setattr(sys, 'stdin', io.StringIO(stdin))
    cli.main()


def test_cli_get_subtree_asks_for_the_subtree_scope(monkeypatch, invoked):
    run_cli(monkeypatch, 'widget', 'get', 'journal', '--subtree', '--type', 'decision,handoff')
    assert invoked[-1][2]['scope'] == 'subtree' and invoked[-1][2]['type'] == 'decision,handoff'


def test_cli_patch_from_flags(monkeypatch, invoked, capsys):
    run_cli(monkeypatch, 'widget', 'patch', 'needs', '--add', '--set', 'text=Run the upgrade', '--set', 'kind=do')
    assert invoked == [('worker', 'widget', {'action': 'patch', 'session': 'worker', 'pane': '3', 'widget': 'needs',
                                             'ops': [{'op': 'add', 'fields': {'text': 'Run the upgrade', 'kind': 'do'}}]})]
    assert json.loads(capsys.readouterr().out) == {'ok': True}


def test_cli_update_with_base_v_for_a_descendant(monkeypatch, invoked):
    run_cli(monkeypatch, 'widget', 'patch', 'needs', '--update', 'n2', '--base-v', '3', '--set', 'state=done',
            '--session', 'child')
    caller, _, args = invoked[0]
    assert caller == 'worker' and args['session'] == 'child'
    assert args['ops'] == [{'op': 'update', 'id': 'n2', 'base_v': 3, 'fields': {'state': 'done'}}]


def test_cli_patch_json_from_stdin_and_set_items(monkeypatch, invoked):
    run_cli(monkeypatch, 'widget', 'patch', 'todo', '-', stdin='{"op": "remove", "id": "t1"}')
    assert invoked[0][2]['ops'] == [{'op': 'remove', 'id': 't1'}]
    run_cli(monkeypatch, 'widget', 'set', 'todo', '--base-rev', '4', stdin='[{"text": "a"}]')
    assert invoked[1][2]['items'] == [{'text': 'a'}] and invoked[1][2]['base_rev'] == 4


def test_cli_notes_get_prints_text_and_set_sends_content(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(cli, 'current_session', lambda explicit=None: {'session': 'worker', 'pane': None})
    monkeypatch.setattr(cli, 'invoke', lambda s, op, args: calls.append(args) or {'content': 'hello\n', 'version': 'v1'})
    run_cli(monkeypatch, 'widget', 'get', 'notes')
    assert capsys.readouterr().out == 'hello\n'
    run_cli(monkeypatch, 'widget', 'set', 'notes', '--base-version', 'v1', stdin='new\n')
    assert calls[1]['content'] == 'new\n' and calls[1]['base_version'] == 'v1'


def test_cli_without_a_detected_session_acts_as_the_named_one(monkeypatch):
    calls = []

    def undetected(explicit=None):
        raise ValueError('cannot detect')
    monkeypatch.setattr(cli, 'current_session', undetected)
    monkeypatch.setattr(cli, 'invoke', lambda s, op, args: calls.append((s, args['session'])) or {})
    run_cli(monkeypatch, 'widget', 'list', '--session', 'worker')
    assert calls == [('worker', 'worker')]
    with pytest.raises(ValueError, match='cannot detect'):
        run_cli(monkeypatch, 'widget', 'list')


def test_cli_patch_needs_an_op(monkeypatch, invoked):
    with pytest.raises(ValueError, match='give OPS'):
        run_cli(monkeypatch, 'widget', 'patch', 'needs')
    with pytest.raises(ValueError, match='KEY=VALUE'):
        run_cli(monkeypatch, 'widget', 'patch', 'needs', '--add', '--set', 'oops')


@pytest.mark.asyncio
async def test_the_session_list_carries_each_sessions_open_needs_for_the_card_badge(dashboard):
    client, _ = dashboard
    await client.patch('/api/sessions/worker/widgets/needs', json={'ops': [
        {'op': 'add', 'fields': {'text': 'a'}}, {'op': 'add', 'fields': {'text': 'b', 'state': 'done'}}]})
    listed = {s['name']: s for s in await _json(await client.get('/api/sessions'))}
    assert (listed['worker']['needs_open'], listed['pm']['needs_open']) == (1, 0)


@pytest.mark.asyncio
async def test_a_kill_finishes_with_an_offline_remote_child_and_keeps_the_ancestor_pane(dashboard, monkeypatch):
    _, rt = dashboard
    rt.sessions['wm'] = _local('wm', rt.sessions['pm']['cwd'])
    rt.sessions['kid'] = _local('kid', rt.sessions['pm']['cwd'])
    store.set_parent('pm', 'wm:2')
    store.set_parent('kid', 'pm:0')
    store.ensure_uid('wm', create=True)
    monkeypatch.setattr(runtime.environments, 'run', AsyncMock())
    remote = AsyncMock(call=AsyncMock(side_effect=RuntimeError('target offline')))
    rt.remotes['worker'] = remote
    await rt.kill('pm')
    assert 'pm' not in rt.sessions
    assert [store.read_meta(c)['parent'] for c in ('worker', 'kid')] == ['wm:2', 'wm:2']
    remote.call.assert_not_called()  # the poll mirrors it later; a kill never waits on a target


def test_the_link_to_a_live_ancestor_is_the_last_hop_up_to_it(dashboard):
    store.set_parent('pm', 'mid:1')
    store.set_parent('mid', 'wm:3')
    store.ensure_uid('wm', create=True)
    assert store.link_to_live_ancestor('pm', {'wm'}) == 'wm:3'
    assert store.link_to_live_ancestor('pm', {'mid', 'wm'}) == 'mid:1'
    assert store.link_to_live_ancestor('pm', set()) is None


def test_widget_set_forwards_only_items_and_base_rev_from_a_pasted_document(monkeypatch):
    monkeypatch.setattr(sys, 'stdin', io.StringIO(json.dumps({'widget': 'needs', 'action': 'get', 'session': 'x', 'rev': 3, 'items': []})))
    args = cli.argparse.Namespace(widget='todo', base_rev=4, base_version=None)
    assert cli._widget_set_args(args) == {'items': [], 'base_rev': 4}


@pytest.mark.asyncio
async def test_the_dashboard_reads_the_board_and_a_stale_reorder_is_409(dashboard):
    client, rt = dashboard
    await rt.hub.tick()
    board = await _json(await client.post('/api/sessions/pm/board', json={}))
    assert [e['session'] for e in board['efforts']] == ['worker'] and board['rev'] == 0
    entry = {'kind': 'effort', 'effort': 'worker', 'uid': board['efforts'][0]['uid']}
    saved = await _json(await client.put('/api/sessions/pm/widgets/board', json={'items': [entry], 'base_rev': 0}))
    assert saved['items'][0]['updated_by'] == {'session': 'user'}
    await _json(await client.put('/api/sessions/pm/widgets/board', json={'items': [], 'base_rev': 0}), 409)
    assert (await _json(await client.post('/api/sessions/pm/board', json={})))['items'][0]['effort'] == 'worker'
