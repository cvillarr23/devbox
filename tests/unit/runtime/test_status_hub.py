"""The status hub: one /proc walk per tick for every reader, the PM subtree as a snapshot
and a server-sent event stream, remote children, and helpers with and without the prompts
and branch features."""
import asyncio
import inspect
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.agents import agent_process
from devbox.agents import listen_ports
from devbox.ci import ci_waits
from devbox.agents import agent_state
from devbox.store import devbox_store as store
from devbox.store import events
from devbox.messaging import messages
from devbox.runtime import notify
from devbox.install import release
from devbox.remote import remote
from devbox.runtime import runtime
from devbox.gateway import server
from devbox.runtime import stalls
from devbox.runtime import status_hub

ME = os.getpid()


@pytest.fixture
def walks(monkeypatch):
    """Count /proc walks; the fake walk finds no agent processes."""
    calls = []

    def processes():
        calls.append(time.monotonic())
        return []
    monkeypatch.setattr(agent_process, 'processes', processes)
    return calls


@pytest.fixture
def rt(tmp_path, monkeypatch, walks):
    gateway, workers = tmp_path / 'gateway', tmp_path / 'workers'
    gateway.mkdir(), workers.mkdir()
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(gateway))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    monkeypatch.setenv('DEVBOX_CONFIG', str(tmp_path / 'config.toml'))
    instance = runtime.Runtime()
    instance.workers_dir = workers
    return instance


def add(rt, name, parent='', kind='local', cwd='/'):
    rt.sessions[name] = {'name': name, 'port': 7690 + len(rt.sessions), 'connection': 'connected',
                         'environment': 'local' if kind == 'local' else 'workers',
                         'target': {'type': kind}, 'cwd': cwd, 'started_at': 1}
    if parent:
        store.update_meta(name, {'parent': parent})


def event(rt, name, hook, pane='0', **extra):
    """A hook of NAME's agent, in the folder the gateway made when the session started."""
    Path(store.session_dir(name)).mkdir(parents=True, exist_ok=True)
    agent_state.record_agent_event(name, pane, 'claude', {'hook_event_name': hook, **extra}, ME)


@pytest.fixture
def prompts(monkeypatch):
    """Pending prompt records by (session, pane), attached the way prompt capture attaches them:
    as `agents[i].prompt` in session_status (on the gateway and on the helper alike)."""
    records = {}
    real = agent_state.session_status

    def session_status(name, discovered=None, create=True):
        status = real(name, discovered)
        for agent in status['agents']:
            if (name, agent['pane']) in records:
                agent['prompt'] = records[name, agent['pane']]
        return status
    monkeypatch.setattr(agent_state, 'session_status', session_status)
    return records


PLAN = {'id': '0-3', 'agent': 'claude', 'type': 'plan', 'created_at': 1.0, 'agent_session_id': 'a',
        'tool_use_id': '', 'source': 'hook', 'status': 'pending', 'plan': {'text': 'Do it', 'path': ''},
        'choices': [{'id': 'yes', 'label': 'Yes'}]}


@pytest.mark.asyncio
async def test_one_proc_walk_per_tick_for_ten_sessions_and_three_streams(rt, walks):
    for i in range(10):
        add(rt, f's{i}', parent='s0' if i else '')
        event(rt, f's{i}', 'UserPromptSubmit')
    rt.notifier = notify.Notifier(notify.Config({'DEVBOX_NTFY_URL': 'http://x', 'DEVBOX_NTFY_TOPIC': 't'}),
                                  send=lambda *a: asyncio.sleep(0))
    streams = [rt.hub.subscribe('s0') for _ in range(3)]
    for second in range(3):
        before = len(walks)
        event(rt, 's3', 'Stop' if second % 2 == 0 else 'UserPromptSubmit')
        await rt.hub.tick()
        # Every reader in that second: the /status route, the listing, the notifier, the nudger, the streams.
        for i in range(10):
            rt.status(f's{i}')
            server.public_entry(rt, f's{i}')
        await rt.notifier.cycle(rt)
        rt._nudge_local()
        for subscriber, _ in streams:
            subscriber.take()
        assert len(walks) - before == 1
    assert all(len(subscriber.sent) == 10 for subscriber, _ in streams)


@pytest.mark.asyncio
async def test_status_route_keeps_its_shape(rt):
    add(rt, 'one')
    event(rt, 'one', 'PermissionRequest')
    before = rt.status('one')  # before the first tick: computed directly
    await rt.hub.tick()
    after = rt.status('one')
    assert set(before) == set(after) == {'state', 'agents', 'unread', 'connection', 'ci_wait'}
    assert after == before and after['state'] == 'waiting' and after['connection'] == 'connected'


@pytest.mark.asyncio
async def test_viewing_a_done_session_only_marks_it_seen(rt):
    add(rt, 'one')
    event(rt, 'one', 'Stop')
    await rt.hub.tick()
    assert rt.status('one')['state'] == 'done'
    assert (await rt.ack('one'))['state'] == 'done'
    await rt.hub.tick()
    found = rt.hub.nodes['one']['attention']
    assert (found['level'], found['reason']) == ('check', 'done') and found['seen_at']


@pytest.mark.asyncio
async def test_ack_on_view_clears_done_at_once_when_opted_in(rt):
    (Path(store.state_dir()).parent / 'config.toml').write_text('[attention]\nack_on_view = true\n')
    add(rt, 'one')
    event(rt, 'one', 'Stop')
    await rt.hub.tick()
    assert (await rt.ack('one'))['state'] == 'idle'
    await rt.hub.tick()
    assert rt.hub.nodes['one']['attention']['level'] == 'idle'


@pytest.mark.asyncio
async def test_tree_nodes_match_the_documented_shape(rt, tmp_path, prompts):
    repo = tmp_path / 'repo'
    (repo / '.git').mkdir(parents=True)
    (repo / '.git/HEAD').write_text('ref: refs/heads/feat/invoice-retry\n')
    add(rt, 'pm')
    add(rt, 'child', parent='pm:0', cwd=str(repo))
    add(rt, 'grandchild', parent='child')
    add(rt, 'deep', parent='grandchild')
    add(rt, 'other')
    event(rt, 'child', 'PermissionRequest', cwd=str(repo))
    prompts['child', '0'] = PLAN
    messages.deliver('child', {'session': 'pm'}, None, 'update', 'hi')
    (Path(store.state_dir()) / 'pr-status.json').write_text(json.dumps({'child': {'ref': 'acme/x#1', 'state': 'OPEN'}}))
    store.update_meta('child', {'title': 'Retry invoices'})
    await rt.hub.tick()
    tree = rt.hub.tree('pm')
    assert set(tree) == {'rev', 'root', 'nodes', 'ended'} and tree['root'] == 'pm'
    assert set(tree['nodes']) == {'pm', 'child', 'grandchild'}  # depth 2
    node = tree['nodes']['child']
    assert set(node) == {'name', 'uid', 'title', 'parent', 'parent_gone', 'depth', 'children', 'environment',
                         'connection', 'state', 'agents', 'prompts', 'unread', 'last_activity_at', 'branch',
                         'pr', 'prs', 'work_item', 'todo', 'ended_at', 'kind', 'handoff', 'auto_nudge', 'auto_approve_plans', 'last_remote_open', 'links', 'link_ids', 'typing', 'typing_by', 'usage', 'provider', 'model', 'stuck',
                         'needs_open', 'blockers', 'widget_revs', 'ci_wait', 'waiting_on', 'holding', 'attention', 'rollup', 'ports'}
    assert node['attention'] == {'level': 'needs', 'reason': 'plan', 'ref': '0-3', 'since': 1.0, 'rev': 0, 'workflow': 'pm',
                                 'steps': [{'id': 'children', 'state': 'done', 'n': 1, 'of': 1},
                                           {'id': 'merged', 'state': 'now', 'n': 0, 'of': 0},
                                           {'id': 'epic', 'state': 'todo'}]}
    assert node['rollup'] == {'needs': 0, 'check': 0, 'unreaped': 0}
    assert tree['nodes']['grandchild']['rollup'] == {'needs': 0, 'check': 0, 'unreaped': 0}
    assert rt.hub.nodes['deep']['rollup'] is None
    assert tree['nodes']['pm']['rollup']['needs'] == 1
    assert node['title'] == 'Retry invoices' and node['parent'] == 'pm' and node['depth'] == 1
    assert node['uid'] == store.ensure_uid('child')
    assert node['children'] == ['grandchild'] and node['state'] == 'waiting' and node['unread'] == 1
    assert node['agents'] == [{'pane': '0', 'agent': 'claude', 'state': 'waiting',
                               'since': node['agents'][0]['since'], 'version': '', 'signals': None}]
    assert node['prompts'] == [PLAN]
    assert node['branch'] == 'feat/invoice-retry' and node['pr']['ref'] == 'acme/x#1'
    assert tree['nodes']['pm']['pr'] is None and tree['nodes']['pm']['depth'] == 0
    assert set(rt.hub.tree('pm', 3)['nodes']) == {'pm', 'child', 'grandchild', 'deep'}
    store.update_meta('other', {'parent': 'gone-pm'})
    await rt.hub.tick()
    assert rt.hub.nodes['other']['parent_gone'] is True


@pytest.mark.asyncio
async def test_prompts_opening_and_ending_are_logged_for_the_parent(rt, prompts):
    add(rt, 'pm')
    add(rt, 'child', parent='pm:0')
    add(rt, 'grandchild', parent='child:0')  # only a PM child is named
    add(rt, 'loose')
    event(rt, 'child', 'UserPromptSubmit')  # the records come from the fixture, not hook capture
    event(rt, 'loose', 'UserPromptSubmit')
    prompts['child', '0'] = PLAN
    prompts['loose', '0'] = PLAN
    await rt.hub.tick()
    assert events.read('pm', 'prompt') == []  # the first tick seeds
    question = {**PLAN, 'id': '0-4', 'type': 'question', 'choices': [],
                'question': {'questions': [{'question': 'Which?', 'options': [{'label': 'Postgres'}, {'label': 'SQLite'}]}]}}
    prompts['child', '0'] = question
    await rt.hub.tick()
    await rt.hub.tick()
    del prompts['child', '0']
    await rt.hub.tick()
    got = [(e['child'], e['action'], e['prompt_id'], e['prompt_type']) for e in events.read('pm', 'prompt')]
    assert got == [('child', 'opened', '0-4', 'question'), ('child', 'ended', '0-3', 'plan'),
                   ('child', 'ended', '0-4', 'question')]
    labels = events.read('pm', 'prompt')
    assert labels[1]['labels'] == {'choices': {'yes': 'Yes'}, 'options': []}
    assert labels[2]['labels']['options'] == ['Postgres', 'SQLite']
    assert events.read('loose', 'prompt') == []  # no parent: nobody to tell
    store.update_meta('child', {'parent_uid': store.GONE_UID})  # the parent this link named has ended
    prompts['child', '0'] = PLAN
    await rt.hub.tick()
    assert len(events.read('pm', 'prompt')) == 3


@pytest.mark.asyncio
async def test_rev_moves_only_on_change_and_patches_carry_whole_changed_nodes(rt):
    add(rt, 'pm')
    add(rt, 'child', parent='pm')
    await rt.hub.tick()
    subscriber, snapshot = rt.hub.subscribe('pm')
    rev = snapshot['rev']
    await rt.hub.tick()
    assert rt.hub.rev == rev and not subscriber.wake.is_set()
    event(rt, 'child', 'UserPromptSubmit')
    await rt.hub.tick()
    got_rev, changes, actions = subscriber.take()
    assert got_rev == rev + 1 and list(changes) == ['child'] and changes['child']['state'] == 'working'
    del rt.sessions['child']
    await rt.hub.tick()
    got_rev, changes, _ = subscriber.take()
    assert got_rev == rev + 2 and changes['child'] is None
    assert changes['pm']['children'] == []  # gone from rt.sessions, not from meta: the parent no longer lists it
    rt.hub.publish_action({'target': 'pm:0', 'prompt_id': '0-1', 'result': 'delivered', 'via': 'pm:pm'})
    assert subscriber.take()[2] == [('action', {'target': 'pm:0', 'prompt_id': '0-1', 'result': 'delivered', 'via': 'pm:pm'})]
    rt.hub.publish_action({'target': 'unrelated:0', 'prompt_id': '0-1', 'result': 'delivered', 'via': 'x'})
    assert subscriber.take()[2] == []


@pytest.mark.asyncio
async def test_failing_hub_is_logged_once_and_status_falls_back(rt, monkeypatch, capsys):
    add(rt, 'one')
    event(rt, 'one', 'UserPromptSubmit')
    await rt.hub.tick()
    assert rt.hub.fresh and rt.status('one')['state'] == 'working'

    def broken(*args):
        raise OSError('disk gone')
    monkeypatch.setattr(rt.hub, '_compute', broken)
    await rt.hub.tick()
    await rt.hub.tick()
    assert capsys.readouterr().out.count('status hub: tick failed: OSError: disk gone') == 1
    event(rt, 'one', 'PermissionRequest')
    assert rt.status('one')['state'] == 'working'  # within STALE the last good tick still serves
    rt.hub.ticked_at -= 6
    assert not rt.hub.fresh
    assert rt.status('one')['state'] == 'waiting'  # stale: computed directly
    seen = []

    async def observe(name, node):
        seen.append(name)
    rt.notifier.observe = observe
    await rt.notifier.cycle(rt)
    assert seen == []  # attention is judged by the hub: a stale hub announces nothing


# --- HTTP and the event stream ---

@pytest_asyncio.fixture
async def client(rt):
    app = server.create_app(rt)
    async with TestClient(TestServer(app), headers={'Authorization': 'Bearer ' + app['token']}) as http:
        yield http, app


async def read_event(response):
    """One server-sent event as (event, id, data), or ('ping', None, None) for a heartbeat."""
    fields = {}
    while True:
        line = (await response.content.readline()).decode().rstrip('\n')
        if line == '':
            if fields:
                return fields.get('event'), fields.get('id'), json.loads(fields['data']) if 'data' in fields else None
            continue
        if line.startswith(':'):
            return 'ping', None, None
        key, _, value = line.partition(': ')
        fields[key] = value


async def ticking(rt):
    while True:
        await rt.hub.tick()
        await asyncio.sleep(.2)


@pytest.mark.asyncio
async def test_tree_route_and_its_auth(rt, client):
    http, _ = client
    add(rt, 'pm')
    add(rt, 'child', parent='pm')
    await rt.hub.tick()
    response = await http.get('/api/sessions/pm/tree?depth=1')
    assert response.status == 200 and set((await response.json())['nodes']) == {'pm', 'child'}
    assert (await http.get('/api/sessions/nobody/tree')).status == 404
    assert (await http.get('/api/sessions/pm/tree?depth=x')).status == 400
    for path in ('/api/sessions/pm/tree', '/api/sessions/pm/tree/events'):
        response = await http.get(path, headers={'Authorization': 'Bearer wrong'})
        assert response.status == 401


@pytest.mark.asyncio
async def test_stream_delivers_a_state_change_within_two_seconds(rt, client, monkeypatch):
    http, _ = client
    monkeypatch.setattr(server, 'PING', .3)
    add(rt, 'pm')
    add(rt, 'child', parent='pm')
    await rt.hub.tick()
    loop = asyncio.create_task(ticking(rt))
    try:
        response = await http.get('/api/sessions/pm/tree/events', headers={'Last-Event-ID': '41'})
        assert response.headers['Content-Type'] == 'text/event-stream'
        assert response.headers['X-Accel-Buffering'] == 'no' and response.headers['Cache-Control'] == 'no-store'
        kind, ident, data = await read_event(response)
        assert kind == 'snapshot' and int(ident) == data['rev'] and set(data['nodes']) == {'pm', 'child'}
        changed = time.monotonic()
        event(rt, 'child', 'PermissionRequest')
        while True:
            kind, ident, data = await asyncio.wait_for(read_event(response), 3)
            if kind == 'patch':
                break
            assert kind == 'ping'
        assert time.monotonic() - changed < 2
        assert int(ident) == data['rev'] and data['nodes']['child']['state'] == 'waiting'
        assert await asyncio.wait_for(read_event(response), 3) == ('ping', None, None)
        response.close()
    finally:
        loop.cancel()


@pytest.mark.asyncio
async def test_open_streams_are_capped(rt, client, monkeypatch):
    http, _ = client
    monkeypatch.setattr(status_hub, 'MAX_STREAMS', 2)
    add(rt, 'pm')
    await rt.hub.tick()
    streams = [await http.get('/api/sessions/pm/tree/events') for _ in range(2)]
    for stream in streams:
        assert (await read_event(stream))[0] == 'snapshot'
    refused = await http.get('/api/sessions/pm/tree/events')
    assert refused.status == 503 and len(rt.hub.subscribers) == 2
    streams[0].close()
    for _ in range(50):
        if len(rt.hub.subscribers) < 2:
            break
        await asyncio.sleep(.05)
    again = await http.get('/api/sessions/pm/tree/events')
    assert again.status == 200 and (await read_event(again))[0] == 'snapshot'
    again.close(), streams[1].close()


@pytest.mark.asyncio
async def test_kill_reads_the_last_state_through_the_hub(rt, monkeypatch):
    add(rt, 'pm')
    add(rt, 'child', parent='pm')
    event(rt, 'child', 'Stop')
    await rt.hub.tick()
    logged = []
    monkeypatch.setattr(rt, '_log_child_ended', lambda name, state, by=None: logged.append((name, state)))
    monkeypatch.setattr(runtime.environments, 'run', AsyncMock())
    await rt.kill('child')
    assert logged == [('child', 'done')]


@pytest.mark.asyncio
async def test_stopping_server_ends_open_streams(rt, client):
    http, app = client
    add(rt, 'pm')
    await rt.hub.tick()
    response = await http.get('/api/sessions/pm/tree/events')
    assert (await read_event(response))[0] == 'snapshot'
    await app.shutdown()  # what the runner does before it waits on open requests
    assert await asyncio.wait_for(response.content.read(), 2) == b''
    assert rt.hub.subscribers == set()



# --- the gateway-wide event stream ---

async def next_event(response, kind):
    """The next event of KIND, skipping pings and other kinds."""
    while True:
        got = await asyncio.wait_for(read_event(response), 3)
        if got[0] == kind:
            return got


async def merged_until(response, ready, view=None):
    """Merge patches into VIEW until `ready(view)`; return the merged nodes.

    A tick that lands mid-change, or a change to another node, can send a patch that lacks the
    one a test waits for, so a test must not assume the first patch holds it."""
    view = {} if view is None else view
    while True:
        _, _, data = await next_event(response, 'patch')
        view.update(data['nodes'])
        if ready(view):
            return view


@pytest.mark.asyncio
async def test_gateway_stream_snapshots_every_session_then_patches_and_ends_killed_ones(rt, client, monkeypatch):
    http, _ = client
    monkeypatch.setattr(server, 'PING', .3)
    monkeypatch.setattr(runtime.environments, 'run', AsyncMock())
    add(rt, 'pm')
    add(rt, 'child', parent='pm')
    add(rt, 'loner')
    await rt.hub.tick()
    loop = asyncio.create_task(ticking(rt))
    try:
        response = await http.get('/api/events', headers={'Last-Event-ID': '41'})
        assert response.headers['Content-Type'] == 'text/event-stream'
        kind, ident, data = await read_event(response)
        assert kind == 'snapshot' and int(ident) == data['rev'] and set(data) == {'rev', 'nodes'}
        assert set(data['nodes']) == {'pm', 'child', 'loner'}
        assert data['nodes']['child']['parent'] == 'pm' and 'depth' not in data['nodes']['child']
        event(rt, 'loner', 'PermissionRequest')
        _, ident, data = await next_event(response, 'patch')
        assert int(ident) == data['rev'] and data['nodes'] == {'loner': rt.hub.nodes['loner']}
        assert data['nodes']['loner']['state'] == 'waiting'
        await rt.kill('child')
        _, _, data = await next_event(response, 'patch')
        assert data['nodes']['child'] is None and data['nodes']['pm']['children'] == []
        response.close()
    finally:
        loop.cancel()


@pytest.mark.asyncio
async def test_gateway_stream_carries_stuck_on_the_node(rt, client, monkeypatch):
    from devbox.agents import proc_info
    from devbox.runtime import stuck
    http, _ = client
    blocked = {'on': False}
    monkeypatch.setenv('DEVBOX_STUCK_AFTER', '0')
    monkeypatch.setattr(stuck, 'SAMPLE_EVERY', 0)
    monkeypatch.setattr(server, 'PING', .3)
    monkeypatch.setattr(proc_info, 'table', lambda: {ME: (1, 'S'), 999: (ME, 'D' if blocked['on'] else 'S')})
    monkeypatch.setattr(proc_info, 'argv', lambda pid: ['ls', '/mnt/share'])
    add(rt, 'loner')
    event(rt, 'loner', 'UserPromptSubmit')
    await rt.hub.tick()
    loop = asyncio.create_task(ticking(rt))
    try:
        response = await http.get('/api/events')
        _, _, snapshot = await read_event(response)
        assert snapshot['nodes']['loner']['stuck'] is None
        blocked['on'] = True
        _, _, data = await next_event(response, 'patch')
        assert data['nodes']['loner']['stuck']['command'] == 'ls /mnt/share'
        assert data['nodes']['loner']['state'] == 'working'
        response.close()
    finally:
        loop.cancel()


@pytest.mark.asyncio
async def test_gateway_stream_follows_spawn_adopt_and_detach(rt, client, monkeypatch):
    http, _ = client
    monkeypatch.setattr(server, 'PING', .3)
    add(rt, 'pm')
    add(rt, 'other')
    await rt.hub.tick()
    loop = asyncio.create_task(ticking(rt))
    try:
        response = await http.get('/api/events')
        _, _, snapshot = await read_event(response)
        add(rt, 'kid', parent='pm')  # what a spawn leaves behind
        view = await merged_until(response, lambda v: v.get('kid') and v['pm']['children'] == ['kid'],
                                  dict(snapshot['nodes']))
        assert view['kid']['parent'] == 'pm'
        await rt.adopt('kid', 'other')
        view = await merged_until(response, lambda v: v['kid']['parent'] == 'other' and v['pm']['children'] == []
                                  and v['other']['children'] == ['kid'], view)
        await rt.detach('kid')
        await merged_until(response, lambda v: v['kid']['parent'] == '' and v['other']['children'] == [], view)
        response.close()
    finally:
        loop.cancel()


@pytest.mark.asyncio
async def test_gateway_stream_carries_a_ci_wait_and_its_end(rt, client, monkeypatch):
    http, _ = client
    monkeypatch.setattr(server, 'PING', .3)
    add(rt, 'pm')
    add(rt, 'kid', parent='pm')
    await rt.hub.tick()
    loop = asyncio.create_task(ticking(rt))
    try:
        response = await http.get('/api/events')
        assert (await read_event(response))[0] == 'snapshot'
        ci_waits.add('kid', 'acme/x#7', '0', 3600)
        _, _, data = await next_event(response, 'patch')
        assert data['nodes']['kid']['ci_wait']['ref'] == 'acme/x#7'
        ci_waits.drop_session('kid')
        _, _, data = await next_event(response, 'patch')
        assert data['nodes']['kid']['ci_wait'] is None
        response.close()
    finally:
        loop.cancel()


@pytest.mark.asyncio
async def test_gateway_stream_gets_one_link_event_without_the_url(rt, client, monkeypatch):
    http, _ = client
    monkeypatch.setenv('DEVBOX_BROWSER_PANEL', '0')
    add(rt, 'pm')
    add(rt, 'child', parent='pm')
    await rt.hub.tick()
    wide = await http.get('/api/events')
    tree = await http.get('/api/sessions/pm/tree/events')
    assert (await read_event(wide))[0] == 'snapshot' and (await read_event(tree))[0] == 'snapshot'
    queued = await rt.operation('child', 'open', {'url': 'https://example.com/secret-path', 'target': 'local'})
    raw = await asyncio.wait_for(wide.content.readuntil(b'\n\n'), 3)
    kind, data = raw.decode().split('\n')[0], json.loads(raw.decode().split('data: ', 1)[1])
    assert kind == 'event: link' and b'secret-path' not in raw
    assert data == {'session': 'child', 'id': queued['id'], 'created_at': rt.browser.requests[queued['id']]['created_at']}
    rt.hub.publish_attention({'session': 'child', 'kind': 'waiting', 'at': 1})
    assert (await asyncio.wait_for(read_event(wide), 3))[0] == 'attention'
    assert not any(s.events for s in rt.hub.subscribers if s.root == 'pm')  # the PM page's stream is unchanged
    wide.close(), tree.close()


@pytest.mark.asyncio
async def test_the_65th_stream_is_refused(rt, client):
    http, _ = client
    add(rt, 'pm')
    await rt.hub.tick()
    for _ in range(status_hub.MAX_STREAMS - 1):
        rt.hub.subscribe_all()
    last = await http.get('/api/sessions/pm/tree/events')  # PM pages and gateway-wide streams share the cap
    assert (await read_event(last))[0] == 'snapshot'
    refused = await http.get('/api/events')
    assert refused.status == 503 and (await refused.json()) == {'error': 'Too many open streams'}
    last.close()


@pytest.mark.asyncio
async def test_child_prompt_reaches_the_gateway_stream_as_one_attention_event_without_ntfy(rt, prompts, monkeypatch):
    clock = [1000.0]
    rt.notifier.clock = lambda: clock[0]
    assert not rt.notifier.enabled
    add(rt, 'pm')
    add(rt, 'child', parent='pm')
    event(rt, 'child', 'UserPromptSubmit')
    subscriber, _ = rt.hub.subscribe_all()
    sent = []
    rt.notifier.send = lambda *a: sent.append(a)
    for second in range(12):
        if second == 2:
            event(rt, 'child', 'PermissionRequest')
            prompts['child', '0'] = PLAN
        await rt.hub.tick()
        await rt.notifier.cycle(rt)
        clock[0] += 1
    attention = [data for kind, data in subscriber.take()[2] if kind == 'attention']
    assert attention == [{'session': 'child', 'level': 'needs', 'reason': 'plan', 'ref': PLAN['id'],
                          'at': 1000.0 + 2 + notify.HOLD, 'prompt_id': PLAN['id'], 'prompt_type': 'plan', 'pm': 'pm'}]
    assert sent == []


# --- remote children and helper features ---

class Target:
    """A remote target running the real helper (remote.rpc) on its own state directory."""

    def __init__(self, gateway, workers, features=release.FEATURES):
        self.gateway, self.workers, self.features = gateway, workers, features

    def on_workers(self, fn, *args):
        os.environ['DEVBOX_STATE_DIR'] = str(self.workers)
        try:
            return fn(*args)
        finally:
            os.environ['DEVBOX_STATE_DIR'] = str(self.gateway)

    async def call(self, request, timeout=15):
        result = self.on_workers(remote.rpc, request)
        if not self.features and request['operation'] == 'snapshot':  # a helper before these features
            for state in result['states'].values():
                state.pop('branch')
                state.pop('ports', None)
                for agent in state['agents']:
                    agent.pop('prompt', None)
        return result


async def poll_remote(rt, name):
    """One poll of NAME's remote, with its background hook mirror finished: Target swaps the process-wide
    DEVBOX_STATE_DIR for each helper call, so a mirror still running would swap it under the tick's thread."""
    await rt._poll_remote(name, rt.remotes[name])
    await asyncio.gather(*rt._hook_tasks.values())


def remote_child(rt, prompts, features=release.FEATURES):
    add(rt, 'pm')
    add(rt, 'child', parent='pm', kind='remote')
    target = Target(Path(store.state_dir()), rt.workers_dir, features)
    rt.remotes['child'] = target
    target.on_workers(event, rt, 'child', 'PermissionRequest')
    prompts['child', '0'] = PLAN
    return target


async def poll_remote(rt, name):
    """Poll NAME's remote and let its background hook sync finish. `Target.on_workers` swaps the process-wide
    state dir, so a sync still running during a tick would swap it under the hub's thread, and an attention
    record read from the workers dir could be written over the gateway's."""
    await rt._poll_remote(name, rt.remotes[name])
    await asyncio.gather(*rt._hook_tasks.values())


@pytest.mark.asyncio
async def test_remote_child_shows_in_the_tree_with_prompts(rt, prompts):
    remote_child(rt, prompts)
    await poll_remote(rt, 'child')
    await rt.hub.tick()
    node = rt.hub.tree('pm')['nodes']['child']
    assert node['state'] == 'waiting' and node['environment'] == 'workers'
    assert [p['id'] for p in node['prompts']] == ['0-3']
    assert set(rt.status('child')) == {'state', 'agents', 'unread', 'connection', 'ci_wait'}


@pytest.mark.asyncio
async def test_helper_without_the_features_still_works_without_prompts(rt, prompts):
    remote_child(rt, prompts, features=())
    await poll_remote(rt, 'child')
    await rt.hub.tick()
    node = rt.hub.tree('pm')['nodes']['child']
    assert node['state'] == 'waiting' and node['prompts'] == [] and node['branch'] == ''
    assert rt.status('child')['state'] == 'waiting'


SERVER = {'port': 8123, 'address': '127.0.0.1', 'pid': 40, 'command': 'python -m http.server 8123'}


@pytest.fixture
def listening(monkeypatch):
    """What the port scan finds, by session; set it to None for a host that can't be scanned."""
    found = {'by_session': {'child': [SERVER]}}
    monkeypatch.setattr(listen_ports, 'scan', lambda: found['by_session'])
    return found


@pytest.mark.asyncio
async def test_a_local_node_lists_its_sessions_ports_and_status_does_not(rt, listening):
    add(rt, 'pm')
    add(rt, 'child', parent='pm')
    await rt.hub.tick()
    nodes = rt.hub.tree('pm')['nodes']
    assert nodes['child']['ports'] == [SERVER] and nodes['pm']['ports'] == []
    assert 'ports' not in rt.status('child')


@pytest.mark.asyncio
async def test_ports_are_null_where_the_host_cannot_be_scanned(rt, listening):
    add(rt, 'child')
    listening['by_session'] = None
    await rt.hub.tick()
    assert rt.hub.nodes['child']['ports'] is None


@pytest.mark.asyncio
async def test_a_remote_node_lists_the_ports_its_helper_found(rt, prompts, listening):
    remote_child(rt, prompts)
    await poll_remote(rt, 'child')
    await rt.hub.tick()
    assert rt.hub.tree('pm')['nodes']['child']['ports'] == [SERVER]
    assert 'ports' not in rt.status('child')


@pytest.mark.asyncio
async def test_a_helper_without_ports_and_an_unreachable_session_report_null(rt, prompts, listening):
    remote_child(rt, prompts, features=())
    add(rt, 'gone', kind='remote')
    await poll_remote(rt, 'child')
    await rt.hub.tick()
    assert rt.hub.nodes['child']['ports'] is None and rt.hub.nodes['gone']['ports'] is None


def connect(monkeypatch, hello):
    """Remote.connect against a helper whose hello is HELLO."""
    link = runtime.Remote({'type': 'ssh'})

    async def opened():
        return hello
    monkeypatch.setattr(link, '_open', opened)
    asyncio.run(link.connect())
    return link


@pytest.mark.parametrize('watch', [[], ['watch']], ids=['zellij without watch', 'zellij with watch'])
def test_previous_gateway_accepts_the_new_helper(monkeypatch, watch):
    """Gateway and workers upgrade separately: a gateway one release older (which accepts
    protocols 2 and 1 and knows no features) connects to this helper."""
    monkeypatch.setattr(remote.shutil, 'which', lambda tool: '/usr/bin/' + tool)
    monkeypatch.setattr(remote.child_session, 'can_watch', lambda: bool(watch))
    hello = remote.rpc({'operation': 'hello'})
    assert hello['protocol'] == release.PROTOCOL == 2 and hello['features'] == ['prompts', 'branch', 'answer', 'input', 'typing', 'usage', 'bao-token', 'secrets-namespace', 'hook-state', 'gh-token', 'signals', 'envelope', 'provider-key', 'telemetry', 'provider-session', 'keychain-ref', 'ports', 'pane-layout', 'git-status', 'archive', 'take-unread', 'provider-models', 'upload', 'provider-spend', 'provider-account-models', 'provider-service-login', 'provider-own-path', 'gateway-read', 'pi', *watch]
    monkeypatch.setattr(release, 'SUPPORTED_PROTOCOLS', frozenset({2, 1}))  # the previous release's
    assert connect(monkeypatch, hello).features == {'prompts', 'branch', 'answer', 'input', 'typing', 'usage', 'bao-token', 'secrets-namespace', 'hook-state', 'gh-token', 'signals', 'envelope', 'provider-key', 'telemetry', 'provider-session', 'keychain-ref', 'ports', 'pane-layout', 'git-status', 'archive', 'take-unread', 'provider-models', 'upload', 'provider-spend', 'provider-account-models', 'provider-service-login', 'provider-own-path', 'gateway-read', 'pi', *watch}


def test_new_gateway_accepts_a_helper_without_features(monkeypatch):
    assert release.SUPPORTED_PROTOCOLS == {2, 1}
    assert connect(monkeypatch, {'version': release.version(), 'protocol': 2}).features == frozenset()


@pytest.mark.asyncio
async def test_previous_gateway_reads_the_new_snapshot(rt, prompts, listening):
    """A gateway one release older stored the snapshot state as is and served it from /status:
    the new keys are extra keys it never reads, and everything it did read is unchanged."""
    target = remote_child(rt, prompts)
    result = await target.call({'operation': 'snapshot', 'sessions': ['child'], 'responses': {}})
    state = json.loads(json.dumps(result))['states']['child']  # crosses the pipe as JSON
    old_status = {**state, 'unread': state.get('unread', 0), 'connection': 'connected'}  # N-1 Runtime.status
    assert old_status['state'] == 'waiting' and old_status['agents'][0]['state'] == 'waiting'
    assert set(state) - {'state', 'agents', 'unread', 'resume'} == {'branch', 'ports'}
    assert state['agents'][0]['prompt'] == PLAN
    n = notify.Notifier(notify.Config({}))
    await n.observe('child', old_status)  # the N-1 notifier reads state and agents only
    assert messages._idle_pane(old_status, None) is None  # the N-1 nudger: a waiting agent is not idle


def test_snapshot_reads_files_only(rt, tmp_path, monkeypatch, prompts):
    """No per-tick work on workers: a snapshot of N sessions starts no process."""
    repo = tmp_path / 'wt'
    gitdir = tmp_path / 'main/.git/worktrees/wt'
    gitdir.mkdir(parents=True)
    repo.mkdir()
    (repo / '.git').write_text(f'gitdir: {gitdir}\n')
    (gitdir / 'HEAD').write_text('ref: refs/heads/feat/x\n')
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(rt.workers_dir))
    names = [f'w{i}' for i in range(5)]
    for name in names:
        event(rt, name, 'UserPromptSubmit', cwd=str(repo))
    prompts['w1', '0'] = PLAN

    def refuse(*args, **kwargs):
        raise AssertionError('snapshot started a process: %r' % (args,))
    monkeypatch.setattr(subprocess.Popen, '__init__', refuse)
    monkeypatch.setattr(os, 'fork', refuse)
    states = remote.rpc({'operation': 'snapshot', 'sessions': names, 'responses': {}})['states']
    assert all(states[n]['branch'] == 'feat/x' for n in names)
    assert states['w1']['agents'][0]['prompt'] == PLAN and 'prompt' not in states['w0']['agents'][0]


# --- store: the branch ---


def test_branch_is_read_again_only_when_head_changes(tmp_path, monkeypatch):
    head = tmp_path / 'repo/.git/HEAD'
    head.parent.mkdir(parents=True)
    (tmp_path / 'repo/sub').mkdir()
    head.write_text('ref: refs/heads/main\n')
    cwd = str(tmp_path / 'repo/sub')
    assert store.branch(cwd) == 'main'
    reads = []
    real = store._read
    monkeypatch.setattr(store, '_read', lambda p: reads.append(p) or real(p))
    assert store.branch(cwd) == 'main' and reads == []
    head.write_text('ref: refs/heads/feat/y\n')
    os.utime(head, ns=(time.time_ns(), time.time_ns() + 10**9))
    assert store.branch(cwd) == 'feat/y' and len(reads) == 1
    head.write_text('0123abcd\n')  # detached
    os.utime(head, ns=(time.time_ns(), time.time_ns() + 2 * 10**9))
    assert store.branch(cwd) == ''
    assert store.branch(str(tmp_path)) == '' and store.branch('') == ''


@pytest.mark.asyncio
async def test_nodes_carry_shell_kind_and_the_browser_marks(rt):
    add(rt, 'pm')
    add(rt, 'kid', parent='pm')
    add(rt, 'pm-sh1', parent='pm')
    store.update_meta('pm-sh1', {'kind': 'shell'})
    rt.browser.last_open['kid'] = 1234.5
    rt.browser.requests['a'] = {'id': 'a', 'session': 'kid', 'status': 'pending'}
    rt.browser.requests['b'] = {'id': 'b', 'session': 'kid', 'status': 'opened'}
    await rt.hub.tick()
    nodes = rt.hub.tree('pm')['nodes']
    assert nodes['pm-sh1']['kind'] == 'shell' and nodes['kid']['kind'] == ''
    assert (nodes['kid']['last_remote_open'], nodes['kid']['links']) == (1234.5, 1)
    assert (nodes['pm']['last_remote_open'], nodes['pm']['links']) == (0, 0)
    assert nodes['kid']['link_ids'] == ['a'] and nodes['pm']['link_ids'] == []


@pytest.mark.asyncio
async def test_link_ids_change_when_one_link_is_swapped_for_another(rt):
    add(rt, 'pm')
    add(rt, 'kid', parent='pm')
    rt.browser.requests['a'] = {'id': 'a', 'session': 'kid', 'status': 'pending'}
    await rt.hub.tick()
    before = rt.hub.rev
    rt.browser.requests['a']['status'] = 'opened'
    rt.browser.requests['b'] = {'id': 'b', 'session': 'kid', 'status': 'pending'}
    await rt.hub.tick()
    node = rt.hub.tree('pm')['nodes']['kid']
    assert node['links'] == 1 and node['link_ids'] == ['b'] and rt.hub.rev > before


@pytest.mark.asyncio
async def test_a_typing_lease_shows_on_the_node_and_not_in_status(rt):
    add(rt, 'pm')
    add(rt, 'kid', parent='pm')
    await rt.hub.tick()
    kid = lambda: rt.hub.tree('pm')['nodes']['kid']
    assert (kid()['typing'], kid()['typing_by']) == (False, [])
    store.take_typing('kid', 'tab-1')
    store.take_typing('kid', 'tab-2')
    await rt.hub.tick()
    assert (kid()['typing'], kid()['typing_by']) == (True, ['tab-1', 'tab-2'])
    assert 'typing' not in status_hub.public_status(rt.hub.status('kid'))
    store.release_typing('kid', 'tab-1')
    store.release_typing('kid', 'tab-2')
    await rt.hub.tick()
    assert (kid()['typing'], kid()['typing_by']) == (False, [])


@pytest.mark.asyncio
async def test_a_pending_ci_wait_shows_on_the_node_until_it_ends(rt):
    add(rt, 'pm')
    add(rt, 'kid', parent='pm')
    kid = lambda: rt.hub.tree('pm')['nodes']['kid']['ci_wait']
    await rt.hub.tick()
    assert kid() is None
    first = ci_waits.add('kid', 'acme/x#7', '0', 3600)
    ci_waits.add('kid', 'acme/x#8', '1', 3600)
    await rt.hub.tick()
    assert kid()['ref'] == 'acme/x#7' and kid()['since'] == first['since']
    assert rt.hub.ci_wait('kid')['ref'] == 'acme/x#7'
    assert rt.status('kid')['ci_wait']['ref'] == 'acme/x#7'  # the top bar polls /status
    ci_waits.drop_session('kid')
    await rt.hub.tick()
    assert kid() is None


@pytest.mark.asyncio
async def test_send_digests_delivers_one_update_to_the_parent(rt, tmp_path, prompts):
    (tmp_path / 'config.toml').write_text('[messages]\nnudge_after = 0\nbatch_window = 0\nwaiting_after = 0\n')
    add(rt, 'pm')
    add(rt, 'child', parent='pm')
    event(rt, 'child', 'UserPromptSubmit')
    await rt.hub.tick()
    await rt.send_digests()
    prompts['child', '0'] = PLAN
    await rt.hub.tick()
    events.append('pm', 'pr', child='child', ref='o/r#1', **{'from': 'draft', 'to': 'ready'})
    time.sleep(0.01)
    await rt.send_digests()
    await rt.send_digests()
    [message] = messages.inbox('pm')
    assert message['from'] == {'session': 'devbox', 'pane': None} and message['kind'] == 'update'
    assert message['body'] == 'needs you: child is waiting on a plan approval · quiet since last wake: child marked o/r#1 ready'
    assert message['urgent']  # a new prompt wakes the PM
    assert messages.inbox('child') == []


@pytest.mark.asyncio
async def test_a_pm_reads_its_descendants_prompts_only(rt, prompts):
    add(rt, 'pm')
    add(rt, 'child', parent='pm')
    add(rt, 'grandchild', parent='child')
    add(rt, 'idle-child', parent='pm')
    add(rt, 'stranger')
    for name in ('child', 'grandchild', 'stranger'):
        event(rt, name, 'UserPromptSubmit')
        prompts[name, '0'] = {**PLAN, 'id': '0-%d' % len(name)}
    await rt.hub.tick()
    got = (await rt.operation('pm', 'prompts', {}))['prompts']
    assert sorted(got) == ['child', 'grandchild'] and got['child'][0]['type'] == 'plan'
    assert (await rt.operation('pm', 'prompts', {'child': 'idle-child'}))['prompts'] == {'idle-child': []}
    with pytest.raises(ValueError, match='not a child'):
        await rt.operation('pm', 'prompts', {'child': 'stranger'})
    with pytest.raises(ValueError, match='not a child'):
        await rt.operation('child', 'prompts', {'child': 'pm'})


@pytest.mark.asyncio
async def test_a_former_pm_still_hears_that_its_last_child_ended(rt, tmp_path, monkeypatch):
    monkeypatch.setattr(runtime.environments, 'run', AsyncMock())  # no real zellij
    (tmp_path / 'config.toml').write_text('[messages]\nnudge_after = 0\nbatch_window = 0\n')
    add(rt, 'pm')
    add(rt, 'child', parent='pm')
    await rt.hub.tick()
    events.append('pm', 'pr', child='child', ref='o/r#1', **{'from': 'ready', 'to': 'merged'})
    time.sleep(0.01)
    await rt.send_digests()
    await rt.kill('child')
    await rt.hub.tick()
    assert rt.hub.nodes['pm']['children'] == []
    time.sleep(0.01)
    await rt.send_digests()
    assert [m['body'] for m in messages.inbox('pm')] == ['needs you: child ended · quiet since last wake: child: o/r#1 merged']


def test_a_pms_cache_for_the_digest_comes_from_its_usage():
    node = {'usage': {'last_at': '2026-12-23T10:00:00.500Z', 'ttl': 300}}
    assert runtime._pm_cache(node) == {'last_at': 1798020000.5, 'ttl': 300}
    assert runtime._pm_cache({'usage': {'last_at': None, 'ttl': None}}) is None
    assert runtime._pm_cache({'usage': {'last_at': 'garbled', 'ttl': 300}}) is None
    assert runtime._pm_cache({'usage': None}) is None


def connect_counting_installs(monkeypatch, hello_after, config):
    """Remote.connect against a helper that answers hello_after[i] on the i-th open; returns installs."""
    link = runtime.Remote(config)
    hellos, installs = list(hello_after), []

    async def opened():
        return hellos.pop(0)

    async def installed(cfg):
        installs.append(cfg)
    monkeypatch.setattr(link, '_open', opened)
    monkeypatch.setattr(link, 'close', lambda: asyncio.sleep(0))
    monkeypatch.setattr(runtime.bootstrap, 'bootstrap', installed)
    asyncio.run(link.connect())
    return installs


def test_auto_bootstrap_refreshes_a_helper_of_another_build_of_this_release(monkeypatch):
    current = {'version': release.version(), 'bundle': runtime.bootstrap.bundle_hash(), 'protocol': 2}
    stale = dict(current, bundle='0' * 64)
    assert connect_counting_installs(monkeypatch, [stale, current], {'type': 'ssh', 'auto_bootstrap': True}) == [
        {'type': 'ssh', 'auto_bootstrap': True}]
    assert connect_counting_installs(monkeypatch, [current], {'type': 'ssh', 'auto_bootstrap': True}) == []
    assert connect_counting_installs(monkeypatch, [stale], {'type': 'ssh'}) == []  # no auto_bootstrap: only logged


def test_bundle_hash_follows_helper_files(monkeypatch, tmp_path):
    from devbox.install import bootstrap
    before = bootstrap.bundle_hash()
    extra = tmp_path / 'events.py'
    extra.write_text('changed')
    sources = bootstrap.bundle_sources()
    monkeypatch.setattr(bootstrap, 'bundle_sources', lambda: [(n, extra if n == 'devbox/store/events.py' else p) for n, p in sources])
    assert bootstrap.bundle_hash.__wrapped__() != before


def test_archive_stamps_the_bundle_hash():
    import base64, io, tarfile
    from devbox.install import bootstrap
    tar = tarfile.open(fileobj=io.BytesIO(base64.b64decode(bootstrap.archive())), mode='r:gz')
    assert tar.extractfile(release.BUNDLE_STAMP).read().decode() == bootstrap.bundle_hash()
    assert 'plugins/devbox/.claude-plugin/plugin.json' in tar.getnames()


@pytest.mark.asyncio
async def test_a_child_crossing_context_high_is_logged_once_for_the_parent(rt, prompts, monkeypatch):
    from devbox import usage
    levels = {'child': None, 'loose': 'high'}
    add(rt, 'pm')
    add(rt, 'child', parent='pm:0')
    add(rt, 'grandchild', parent='child:0')  # only a PM child is named
    add(rt, 'loose')
    event(rt, 'child', 'UserPromptSubmit')
    event(rt, 'loose', 'UserPromptSubmit')
    monkeypatch.setattr(usage, 'for_status', lambda status, *a, **k: {'level': levels[status['name']], 'pct': 85, 'context': 1}
                        if status.get('name') in levels else None)
    monkeypatch.setattr(status_hub.agent_state, 'session_status', lambda name, discovered, create: {'name': name, 'state': 'idle', 'agents': []})
    await rt.hub.tick()
    assert events.read('pm', 'context_high') == []  # the first tick only seeds
    levels['child'] = 'high'
    await rt.hub.tick()
    await rt.hub.tick()  # still high: no second event
    assert [(e['child'], e['pct']) for e in events.read('pm', 'context_high')] == [('child', 85)]
    levels['child'] = None
    await rt.hub.tick()
    levels['child'] = 'high'
    await rt.hub.tick()
    assert len(events.read('pm', 'context_high')) == 2  # crossing again is news
    assert events.read('loose', 'context_high') == []  # no parent: nobody to tell


@pytest.mark.asyncio
async def test_only_a_pm_child_is_named_for_context_high(rt, prompts, monkeypatch):
    from devbox import usage
    levels = {'worker': None, 'sub-pm': None}
    add(rt, 'pm')
    add(rt, 'worker', parent='pm:0')
    add(rt, 'sub-pm', parent='pm:0')
    add(rt, 'leaf', parent='sub-pm:0')
    monkeypatch.setattr(usage, 'for_status', lambda status, *a, **k: {'level': levels[status['name']], 'pct': 90, 'context': 1}
                        if status.get('name') in levels else None)
    monkeypatch.setattr(status_hub.agent_state, 'session_status', lambda name, discovered, create: {'name': name, 'state': 'idle', 'agents': []})
    await rt.hub.tick()
    levels.update(worker='high', **{'sub-pm': 'high'})
    await rt.hub.tick()
    assert [e['child'] for e in events.read('pm', 'context_high')] == ['sub-pm']  # a worker's agent auto-compacts


@pytest.mark.asyncio
async def test_a_child_stuck_in_an_uninterruptible_wait_is_flagged_and_reported(rt, prompts, monkeypatch):
    from devbox.agents import proc_info
    from devbox.runtime import stuck
    blocked = {'on': False}
    monkeypatch.setenv('DEVBOX_STUCK_AFTER', '0')
    monkeypatch.setattr(stuck, 'SAMPLE_EVERY', 0)
    monkeypatch.setattr(proc_info, 'table', lambda: {ME: (1, 'S'), 999: (ME, 'D' if blocked['on'] else 'S')})
    monkeypatch.setattr(proc_info, 'argv', lambda pid: ['ls', '/mnt/share'])
    add(rt, 'pm')
    add(rt, 'child', parent='pm:0')
    event(rt, 'child', 'UserPromptSubmit')
    await rt.hub.tick()
    assert rt.hub.nodes['child']['stuck'] is None and events.read('pm', 'stuck') == []
    blocked['on'] = True
    await rt.hub.tick()
    await rt.hub.tick()  # still stuck: no second event
    node = rt.hub.nodes['child']
    assert node['state'] == 'working' and node['stuck']['command'] == 'ls /mnt/share' and node['stuck']['state'] == 'D'
    assert rt.status('child')['stuck']['pid'] == 999
    assert [e['action'] for e in events.read('pm', 'stuck')] == ['opened']
    lines, urgent, _ = messages._digest_lines(events.read('pm', 'stuck'), {}, {}, 'pm')
    assert urgent and 'child looks stuck: ls /mnt/share' in lines[0]
    blocked['on'] = False
    await rt.hub.tick()
    assert rt.hub.nodes['child']['stuck'] is None
    assert [e['action'] for e in events.read('pm', 'stuck')] == ['opened', 'cleared']


def signal(name, hook, pane='0', **extra):
    agent_state.record_hook_signal(name, pane, 'claude', {'hook_event_name': hook, 'session_id': 'c1', **extra})


def logged(name):
    kinds = ('subagent', 'compact', 'checkpoint', 'summary', 'stop_failure')
    return [{k: v for k, v in e.items() if k != 'at'} for e in events.read(name, limit=0) if e['type'] in kinds]


@pytest.mark.asyncio
async def test_nodes_carry_each_agents_signals_and_version(rt, tmp_path):
    transcript = tmp_path / 't.jsonl'
    transcript.write_text(json.dumps({'type': 'user', 'version': '2.1.358'}) + '\n')
    add(rt, 'one')
    event(rt, 'one', 'SessionStart', session_id='c1', transcript_path=str(transcript))
    signal('one', 'PreCompact', trigger='auto')
    await rt.hub.tick()
    agent = rt.hub.nodes['one']['agents'][0]
    assert agent['version'] == '2.1.358'
    assert agent['signals'] == {'compact': {'at': agent['signals']['compact']['at'], 'trigger': 'auto', 'count': 1}}


@pytest.mark.asyncio
async def test_signals_of_an_earlier_conversation_are_not_shown(rt):
    add(rt, 'one')
    event(rt, 'one', 'SessionStart', session_id='old')
    signal('one', 'PreCompact', trigger='auto')  # written for c1
    await rt.hub.tick()
    assert rt.hub.nodes['one']['agents'][0]['signals'] is None


@pytest.mark.asyncio
async def test_new_signals_are_logged_once_in_the_sessions_own_log(rt):
    add(rt, 'one')
    event(rt, 'one', 'SessionStart', session_id='c1')
    signal('one', 'PreCompact', trigger='auto')
    await rt.hub.tick()
    assert logged('one') == []  # the first tick only seeds
    signal('one', 'SubagentStart', agent_id='a1', agent_type='Explore')
    signal('one', 'PreCompact', trigger='manual')
    signal('one', 'PostToolUse', tool_name='Bash', tool_input={'command': 'gh pr create --fill'},
           tool_response={'stdout': 'https://github.com/o/r/pull/7'})
    signal('one', 'StopFailure', error='rate_limit')
    await rt.hub.tick()
    await rt.hub.tick()
    signal('one', 'SubagentStop', agent_id='a1', agent_type='Explore')
    signal('one', 'Stop', last_assistant_message='Opened the PR.')
    await rt.hub.tick()
    assert logged('one') == [
        {'type': 'subagent', 'pane': '0', 'action': 'started', 'id': 'a1', 'agent_type': 'Explore'},
        {'type': 'compact', 'pane': '0', 'trigger': 'manual'},
        {'type': 'checkpoint', 'pane': '0', 'kind': 'pr', 'text': 'https://github.com/o/r/pull/7'},
        {'type': 'stop_failure', 'pane': '0', 'error': 'rate_limit'},
        {'type': 'subagent', 'pane': '0', 'action': 'stopped', 'id': 'a1', 'agent_type': 'Explore'},
        {'type': 'summary', 'pane': '0', 'text': 'Opened the PR.'},
    ]


@pytest.mark.asyncio
async def test_remote_signals_survive_an_unreachable_tick_without_repeats(rt):
    add(rt, 'far', kind='ssh')
    agent = {'pane': '0', 'agent': 'claude', 'state': 'working', 'since': 1, 'session_id': 'c1'}
    rt.remote_states['far'] = {'state': 'working', 'agents': [agent]}  # a helper without the signals feature
    await rt.hub.tick()
    assert rt.hub.nodes['far']['agents'][0]['signals'] is None
    signals = {'session_id': 'c1', 'compact': {'at': 5, 'trigger': 'auto', 'count': 1}}
    rt.remote_states['far'] = {'state': 'working', 'agents': [{**agent, 'signals': signals}]}
    await rt.hub.tick()
    rt.remote_states['far'] = {'state': 'unavailable', 'agents': []}
    await rt.hub.tick()
    rt.remote_states['far'] = {'state': 'working', 'agents': [{**agent, 'signals': signals}]}
    await rt.hub.tick()
    assert logged('far') == [{'type': 'compact', 'pane': '0', 'trigger': 'auto'}]


@pytest.mark.asyncio
async def test_a_remote_child_gets_the_same_attention_as_a_local_one(rt, prompts):
    remote_child(rt, prompts)
    add(rt, 'local-child')
    event(rt, 'local-child', 'PermissionRequest')
    prompts['local-child', '0'] = PLAN
    await poll_remote(rt, 'child')
    await rt.hub.tick()
    remote, local = rt.hub.nodes['child']['attention'], rt.hub.nodes['local-child']['attention']
    assert (remote['level'], remote['reason'], remote['ref']) == (local['level'], local['reason'], local['ref']) == ('needs', 'plan', '0-3')
    assert rt.hub.nodes['pm']['rollup'] == {'needs': 1, 'check': 0, 'unreaped': 0}


@pytest.mark.asyncio
async def test_a_working_session_stalls_after_the_threshold_without_progress(rt, monkeypatch):
    add(rt, 'one')
    event(rt, 'one', 'UserPromptSubmit')
    await rt.hub.tick()
    assert rt.hub.nodes['one']['attention']['reason'] == 'working'
    later = time.time() + 20 * 60
    monkeypatch.setattr(status_hub.time, 'time', lambda: later)
    await rt.hub.tick()
    assert (rt.hub.nodes['one']['attention']['level'], rt.hub.nodes['one']['attention']['reason']) == ('check', 'stalled')
    assert server.public_entry(rt, 'one')['attention'] == rt.hub.nodes['one']['attention']
    (Path(store.state_dir()).parent / 'config.toml').write_text('[attention]\nstall_minutes = 30\n')
    await rt.hub.tick()
    assert rt.hub.nodes['one']['attention']['reason'] == 'working'


@pytest.mark.asyncio
async def test_a_resolved_cause_is_pruned_from_the_record_so_it_can_raise_again(rt, prompts):
    add(rt, 'one')
    event(rt, 'one', 'PermissionRequest')
    prompts['one', '0'] = PLAN
    await rt.hub.tick()
    store.update_attention('one', lambda r: {**r, 'dismissed': ['prompt:0-3']})
    await rt.hub.tick()
    assert rt.hub.nodes['one']['attention']['level'] == 'idle'
    del prompts['one', '0']
    event(rt, 'one', 'UserPromptSubmit')
    await rt.hub.tick()  # judges the prompt gone and queues the prune
    await rt.hub.tick()  # writes it
    assert store.read_attention('one')['dismissed'] == []
    event(rt, 'one', 'PermissionRequest')
    prompts['one', '0'] = PLAN
    await rt.hub.tick()
    assert rt.hub.nodes['one']['attention']['reason'] == 'plan'


@pytest.mark.asyncio
async def test_an_unreachable_remote_session_keeps_its_dismissals(rt, prompts):
    remote_child(rt, prompts)
    await poll_remote(rt, 'child')
    await rt.hub.tick()
    store.update_attention('child', lambda r: {**r, 'dismissed': ['prompt:0-3']})
    rt.remote_states['child'] = {'state': 'unavailable', 'agents': []}
    await rt.hub.tick()
    await rt.hub.tick()
    assert store.read_attention('child')['dismissed'] == ['prompt:0-3']


@pytest.mark.asyncio
async def test_spike_milestones_are_recorded_from_checkpoints_and_the_done_report(rt):
    from devbox.messaging import message_router
    add(rt, 'pm')
    add(rt, 'spike', parent='pm')
    store.update_attention('spike', lambda r: {**r, 'workflow': 'spike'})
    event(rt, 'spike', 'SessionStart', session_id='c1')
    signal('spike', 'PostToolUse', tool_name='Artifact', tool_input={'file_path': 'a.html'},
           tool_response='https://claude.ai/artifact/abc')
    await rt.hub.tick()
    await rt.hub.tick()
    record = store.read_attention('spike')
    assert record['marks']['artifact'] > 0
    found = rt.hub.nodes['spike']['attention']
    assert (found['level'], found['reason']) == ('needs', 'step')
    message_router._record_done('pm', 'spike', store.ensure_uid('spike'), 1)
    assert store.read_attention('spike')['marks']['report'] > 0


@pytest.mark.asyncio
async def test_a_stalled_child_is_logged_for_its_pm(rt, monkeypatch):
    add(rt, 'pm')
    add(rt, 'child', parent='pm')
    event(rt, 'child', 'UserPromptSubmit')
    await rt.hub.tick()
    later = time.time() + stalls.WORKING_AFTER + 5
    monkeypatch.setattr(status_hub.time, 'time', lambda: later)
    await rt.hub.tick()
    [record] = events.read('pm', 'stalled', 0)
    assert (record['child'], record['action'], record['reason']) == ('child', 'opened', 'working')


@pytest.mark.asyncio
async def test_red_checks_a_child_gave_up_on_are_logged_for_its_pm(rt, monkeypatch):
    add(rt, 'pm')
    for name in ('quiet', 'talker'):
        add(rt, name, parent='pm')
        event(rt, name, 'Stop')
    await rt.hub.tick()
    red = {'state': 'OPEN', 'draft': False, 'checks': 'FAILURE', 'failed': ['build']}
    (Path(store.state_dir()) / 'pr-status.json').write_text(json.dumps(
        {'quiet': {**red, 'ref': 'acme/web#1'}, 'talker': {**red, 'ref': 'acme/web#2'}}))
    await rt.hub.tick()
    messages.deliver('pm', {'session': 'talker'}, None, 'question', 'the test fails on main too; skip it?')
    later = time.time() + stalls.GAVE_UP_AFTER + 5
    monkeypatch.setattr(status_hub.time, 'time', lambda: later)
    await rt.hub.tick()
    assert [(r['child'], r['ref']) for r in events.read('pm', 'ci_gave_up', 0)] == [('quiet', 'acme/web#1')]


@pytest.mark.asyncio
async def test_a_childs_first_hook_is_logged_as_started_for_its_pm_once(rt):
    add(rt, 'pm')
    add(rt, 'early', parent='pm')
    event(rt, 'early', 'UserPromptSubmit')
    add(rt, 'child', parent='pm')
    store.update_meta('child', {'uid': 'u-1'})
    add(rt, 'loner')
    await rt.hub.tick()  # the first tick only seeds: `early` started before it
    await rt.hub.tick()
    assert events.read('pm', 'child_started', 0) == []  # `child` has run no hook yet
    event(rt, 'child', 'UserPromptSubmit')
    event(rt, 'loner', 'UserPromptSubmit')
    await rt.hub.tick()
    await rt.hub.tick()
    assert [(r['child'], r['child_uid']) for r in events.read('pm', 'child_started', 0)] == [('child', 'u-1')]
    store.update_meta('child', {'uid': 'u-2'})  # the name reused by a new session
    await rt.hub.tick()
    assert [r['child_uid'] for r in events.read('pm', 'child_started', 0)] == ['u-1', 'u-2']


@pytest.mark.asyncio
async def test_a_child_given_its_uid_after_it_started_is_not_reported_again(rt):
    add(rt, 'pm')
    add(rt, 'child', parent='pm')
    await rt.hub.tick()
    event(rt, 'child', 'UserPromptSubmit')
    await rt.hub.tick()
    store.ensure_uid('child', create=True)  # uids are given lazily, e.g. on the child's first done
    await rt.hub.tick()
    assert [r['child'] for r in events.read('pm', 'child_started', 0)] == ['child']


# --- Stats: the tick meter and the per-session sidecar ---

def _usage_status(name, discovered=None, create=True):
    signals = {'session_id': 'c1', 'failures': {'count': 2}, 'subagents': {'done': 1, 'seconds': 4}}
    return {'state': 'working', 'agents': [{'agent': 'claude', 'session_id': 'c1', 'updated_at': 1, 'signals': signals}]}


@pytest.mark.asyncio
async def test_ticks_are_timed_and_a_failed_one_is_counted(rt, monkeypatch, capsys):
    add(rt, 'one')
    await rt.hub.tick()

    def broken(*args):
        raise OSError('disk gone')
    monkeypatch.setattr(rt.hub, '_compute', broken)
    await rt.hub.tick()
    (day,) = rt.hub.meter.pending().values()
    assert sum(day['counts']) == 2 and day['failures'] == 1


@pytest.mark.asyncio
async def test_the_hub_keeps_each_sessions_sidecar_on_its_worker_thread(rt, monkeypatch):
    import threading
    from devbox import usage
    from devbox.store import stats
    totals = {'input': 100, 'output': 10, 'read': 0, 'write_5m': 0, 'write_1h': 0}
    add(rt, 'one')
    store.update_meta('one', {'title': 't'})
    monkeypatch.setattr(status_hub.agent_state, 'session_status', _usage_status)
    monkeypatch.setattr(usage, 'for_status', lambda status, *a, **k: {
        'model': 'claude-opus-5-5', 'totals': totals, 'models': {'claude-opus-5-5': {'totals': totals, 'cost': 0.1}}})
    writes, real = [], stats.record

    def record(*args, **kwargs):
        writes.append(threading.current_thread() is threading.main_thread())
        return real(*args, **kwargs)
    monkeypatch.setattr(stats, 'record', record)
    await rt.hub.tick()
    await rt.hub.tick()  # nothing changed: nothing written
    assert writes == [False]
    car = json.loads((Path(store.session_dir('one')) / stats.SIDECAR).read_text())
    (day,) = car['days'].values()
    assert day['tokens']['opus-5-5']['input'] == 100 and day['failures'] == 2 and car['env_type'] == 'local'


@pytest.mark.asyncio
async def test_a_failed_sidecar_write_does_not_fail_the_tick(rt, monkeypatch, capsys):
    from devbox.store import stats
    add(rt, 'one')
    store.update_meta('one', {'title': 't'})
    monkeypatch.setattr(status_hub.agent_state, 'session_status', _usage_status)

    def broken(*args, **kwargs):
        raise OSError('disk full')
    monkeypatch.setattr(stats, 'record', broken)
    await rt.hub.tick()
    assert rt.hub.fresh and 'could not record stats: disk full' in capsys.readouterr().out


@pytest.mark.asyncio
async def test_remote_snapshot_age_is_observed_per_tick_by_env_type(rt, monkeypatch):
    from devbox.store import stats
    seen = []
    monkeypatch.setattr(stats, 'observe_value', lambda name, value, **fields: seen.append((name, round(value), fields)))
    add(rt, 'near')
    add(rt, 'far', kind='ssh')
    add(rt, 'unfetched', kind='kubernetes')
    rt.remote_fetched['far'] = time.monotonic() - 7
    await rt.hub.tick()
    assert seen == [('perf.remote_snapshot_age_seconds', 7, {'env_type': 'ssh'})]


def spooled_skills():
    from devbox.store import stats
    return sorted((c['fields']['skill'], c['fields']['role'], c['fields']['family'], c['value'])
                  for c in stats.report(1)['days'][0]['counters'] if c['name'] == 'agent.skill')


@pytest.mark.asyncio
async def test_spooled_counters_are_counted_with_the_sessions_role_and_model(rt):
    from devbox.store import counter_spool, stats
    stats.reset_live()
    add(rt, 'boss')
    add(rt, 'kid', parent='boss')
    add(rt, 'far', parent='boss', kind='ssh')
    counter_spool.append('boss', 'agent.skill', skill='devbox:devbox-spawn')
    counter_spool.append('kid', 'agent.skill', skill='my-private-skill')
    rt.remote_states['far'] = {'state': 'working', 'agents': [], 'usage': {'model': 'claude-sonnet-4-6'}}
    rt._queue_spooled('far', [{'n': 'agent.skill', 'f': {'skill': 'superpowers:writing-plans'}, 'v': 1}])
    await rt.hub.tick()
    await rt.hub.tick()  # each counter is counted once
    assert rt.spooled_telemetry == {}
    assert spooled_skills() == [('devbox-spawn', 'pm', 'other', 1), ('my-private-skill', 'worker', 'other', 1),
                                ('superpowers.writing-plans', 'worker', 'sonnet-4', 1)]
    stats.reset_live()


@pytest.mark.asyncio
async def test_a_remote_sessions_skill_before_its_first_turn_counts_its_launch_model(rt):
    from devbox.store import stats
    stats.reset_live()
    add(rt, 'far', kind='ssh')
    store.write_launch('far', {'agent': 'claude', 'model': 'sonnet', 'effort': 'high'})
    add(rt, 'old', kind='ssh')  # spawned before launch records
    for name in ('far', 'old'):
        rt.remote_states[name] = {'state': 'working', 'agents': [{'pane': '0', 'agent': 'claude', 'state': 'working', 'updated_at': 1}]}
        rt._queue_spooled(name, [{'n': 'agent.skill', 'f': {'skill': 'devbox:devbox-msg'}, 'v': 1}])
    await rt.hub.tick()
    assert spooled_skills() == [('devbox-msg', 'worker', 'claude', 1), ('devbox-msg', 'worker', 'sonnet', 1)]
    stats.reset_live()


def test_a_helper_flood_waits_capped_and_counts_the_rest_as_dropped(rt):
    from devbox.store import stats
    stats.reset_live()
    record = {'n': 'agent.skill', 'f': {'skill': 'x'}, 'v': 1}
    rt._queue_spooled('far', [record] * (stats.MAX_SPOOLED - 1))
    rt._queue_spooled('far', [record] * 3)
    rt._queue_spooled('far', 'not a list')
    assert len(rt.spooled_telemetry['far']) == stats.MAX_SPOOLED
    dropped = [c for c in stats.report(1)['days'][0]['counters'] if c['name'] == 'telemetry.dropped']
    assert dropped == [{'name': 'telemetry.dropped', 'fields': {'reason': 'cap'}, 'value': 2}]
    stats.reset_live()


@pytest.mark.asyncio
async def test_a_watch_for_a_merge_shows_waiting_on_and_an_expired_one_does_not(rt):
    add(rt, 'pm')
    add(rt, 'kid', parent='pm')
    now = time.time()
    ci_waits.add('kid', 'acme/x#7', 3600, '0', now=now, watch='pr', until='merged')
    await rt.hub.tick()
    node = rt.hub.tree('pm')['nodes']['kid']
    assert node['waiting_on']['ref'] == 'acme/x#7' and node['ci_wait'] is None and node['holding']
    assert (node['attention']['level'], node['attention']['reason']) == ('ontrack', 'waiting_on')
    ci_waits.drop_session('kid')
    ci_waits.add('kid', 'acme/x#7', 1, '0', now=now - 100, watch='pr', until='merged')  # timed out, not yet dropped
    await rt.hub.tick()
    node = rt.hub.tree('pm')['nodes']['kid']
    assert node['waiting_on'] is None and not node['holding']


@pytest.mark.asyncio
async def test_a_child_with_only_a_run_watch_holds_and_is_not_stalled(rt):
    add(rt, 'pm')
    add(rt, 'kid', parent='pm')
    ci_waits.add('kid', 'acme/x', 3600, '0', now=time.time(), watch='run', until='completed', workflow='release', branch='')
    await rt.hub.tick()
    node = rt.hub.tree('pm')['nodes']['kid']
    assert node['holding'] and node['waiting_on'] is None and node['ci_wait'] is None


@pytest.mark.asyncio
async def test_a_provider_session_shows_its_provider_and_a_chip_priced_by_its_model_list(rt, monkeypatch):
    from devbox import usage
    from devbox.runtime import provider_models
    totals = {'input': 1000, 'output': 1000, 'read': 0, 'write_5m': 0, 'write_1h': 0}
    add(rt, 'cheap')
    add(rt, 'plan')
    add(rt, 'far', kind='ssh')
    rt.sessions['cheap']['provider'] = _provider_record('ogo', 'glm-5.3')
    rt.sessions['far']['provider'] = _provider_record('ogo', 'glm-5.3')
    agent_state.write_spawn('plan', {'agent': 'claude', 'model': 'sonnet', 'provider': 'ogo'})  # the agent can write this
    monkeypatch.setattr(status_hub.agent_state, 'session_status', _usage_status)
    monkeypatch.setattr(usage, 'for_status', lambda status, *a, **k: {
        'context': 92_000, 'model': 'glm-5.3', 'totals': totals, 'cost': None, 'pct': 46, 'level': None,
        'models': {'glm-5.3': {'totals': totals, 'cost': None}}})
    config = {'label': 'OpenCode Go', 'anthropic_url': 'https://opencode.ai/inference/go/anthropic', 'models': 'opencode'}
    monkeypatch.setattr(status_hub.providers, 'load', lambda: {'ogo': config})
    entry = {'id': 'glm-5.3', 'context': 1_000_000, 'price_in': 1.4, 'price_out': 4.4, 'price_read': None, 'billing': 'subscription'}
    monkeypatch.setattr(provider_models, 'cached', lambda ident, conf, model, target=None: entry if (ident, model) == ('ogo', 'glm-5.3') else None)
    monkeypatch.setattr(provider_models, 'fresh', lambda ident, conf, target=None: True)
    await rt.hub.tick()
    node = rt.hub.nodes['cheap']
    assert node['provider'] == {'id': 'ogo', 'label': 'OpenCode Go', 'model': 'glm-5.3', 'billing': 'subscription'}
    assert {k: node['usage'][k] for k in ('context', 'pct', 'window', 'cost', 'billing')} == {
        'context': 92_000, 'pct': 9, 'window': 1_000_000, 'cost': None, 'billing': 'subscription'}
    assert rt.hub.nodes['plan']['provider'] is None and 'billing' not in rt.hub.nodes['plan']['usage']
    assert rt.hub.nodes['far']['provider'] == node['provider']


def _provider_record(ident, model):
    """The provider record Runtime._record_provider keeps on a gateway entry."""
    return {'provider': ident, 'base_url': 'https://x.example.com', 'key_ref': 'env:KEY', 'model': model, 'small_model': model}


@pytest.mark.asyncio
async def test_cold_model_lists_are_fetched_a_few_at_a_time_and_a_failing_one_backs_off(rt, monkeypatch):
    from devbox.runtime import provider_models
    for ident in ('a', 'b', 'c'):
        add(rt, 's' + ident)
        rt.sessions['s' + ident]['provider'] = _provider_record(ident, 'm')
    monkeypatch.setattr(status_hub.providers, 'load', lambda: {i: {'anthropic_url': 'https://x.example.com', 'models': 'opencode'} for i in 'abc'})
    monkeypatch.setattr(provider_models, 'fresh', lambda ident, conf, target=None: False)
    now, asked, gate = [1000.0], [], asyncio.Event()
    logins = set()
    monkeypatch.setattr(rt, 'login_remote', lambda: 'far')
    monkeypatch.setattr(status_hub.time, 'monotonic', lambda: now[0])

    async def list_models(ident, timeout, login_remote=None, target=None):
        asked.append(ident)
        logins.add(login_remote)
        await gate.wait()
        return {'models': [], 'error': 'HTTP 500'}
    monkeypatch.setattr(provider_models, 'list_models', list_models)

    async def tick():
        """Run a tick and let its asks reach the gate."""
        await rt.hub.tick()
        for _ in range(10):
            await asyncio.sleep(0)

    async def settle():
        """Wait for the running asks to end. The clock is fixed here, so count loop turns."""
        for _ in range(100):
            if not rt.hub._warming:
                return
            await asyncio.sleep(0)
        raise AssertionError('model-list asks did not end')

    async def tick_and_settle():
        await rt.hub.tick()
        await settle()

    await tick()
    await tick()
    assert asked == ['a', 'b']  # two at a time; a running ask isn't started again
    assert logins == {'far'}
    gate.set()
    await settle()
    await tick_and_settle()
    assert asked == ['a', 'b', 'c']
    await tick_and_settle()
    now[0] += status_hub.WARM_EVERY
    await tick_and_settle()
    assert asked.count('a') == 2  # asked again after a minute
    now[0] += status_hub.WARM_EVERY
    await tick_and_settle()
    assert asked.count('a') == 2  # then waits twice as long
    now[0] += status_hub.WARM_EVERY
    await tick_and_settle()
    assert asked.count('a') == 3 and rt.hub.nodes['sa']['provider']['billing'] == 'per_token'


@pytest.mark.asyncio
async def test_a_remote_loopback_providers_list_is_read_on_the_sessions_own_target(rt, monkeypatch):
    from devbox.runtime import provider_models
    for name in ('here', 'far', 'gone'):
        add(rt, name, kind='local' if name == 'here' else 'ssh')
        rt.sessions[name]['provider'] = _provider_record('ollama', 'm')
    rt.sessions['gone']['connection'] = 'disconnected'
    rt.sessions['gone']['target'] = {'type': 'ssh', 'host': 'gone.example.com'}
    rt.targets[rt.sessions['far']['environment']] = dict(rt.sessions['far']['target'])
    monkeypatch.setattr(status_hub.providers, 'load', lambda: {'ollama': {'anthropic_url': 'http://localhost:11434',
                                                                          'models': 'ollama'}})
    monkeypatch.setattr(provider_models, 'fresh', lambda ident, conf, target=None: False)
    asked = []

    async def list_models(ident, timeout, login_remote=None, target=None):
        asked.append(target.environment if target else None)
        return {'models': []}
    monkeypatch.setattr(provider_models, 'list_models', list_models)
    await rt.hub.tick()
    for _ in range(10):
        await asyncio.sleep(0)
    assert sorted(asked, key=str) == sorted([None, rt.sessions['far']['environment']], key=str)


def test_the_backoff_doubles_up_to_its_ceiling():
    assert status_hub._backed_off(None, 10) == (10 + status_hub.WARM_EVERY, status_hub.WARM_EVERY)
    assert status_hub._backed_off((0, 120), 10) == (250, 240)
    assert status_hub._backed_off((0, status_hub.WARM_MAX), 10) == (10 + status_hub.WARM_MAX, status_hub.WARM_MAX)


# --- a kill during a tick: the worker thread must not bring the ended session's folder back -------------------

def end(name):
    """Move NAME's folder away as a kill does; the tick's thread finds out only when it looks."""
    folder = Path(store.session_dir(name))
    if folder.exists():
        folder.rename(folder.parent.parent / ('ended-' + name))


def folder_exists(name):
    return Path(store.session_dir(name)).exists()


def end_before_lock(monkeypatch, rt, name):
    """End NAME at the last moment: as someone is about to take its session lock."""
    real = store._locked

    def locked(who, *args, **kwargs):
        if who == name:
            rt.sessions.pop(name, None)
            end(name)
        return real(who, *args, **kwargs)
    monkeypatch.setattr(store, '_locked', locked)


def dead_agent(rt, name):
    """A record of an agent whose process is gone, as a kill leaves it."""
    event(rt, name, 'Stop')
    record = Path(agent_state._agents_dir(name), '0.json')
    record.write_text(json.dumps({**json.loads(record.read_text()), 'pid': 2 ** 22 + 1}))


@pytest.fixture
def codex(monkeypatch):
    """A Codex agent in kid's pane 0 that only its daemon knows (no hooks), waiting on an approval."""
    process = {'agent': 'codex', 'session': 'kid', 'pane': '0', 'pid': ME, 'pid_start': 'x', 'cwd': '/', 'resumed': ''}
    monkeypatch.setattr(agent_process, 'processes', lambda: [process])
    monkeypatch.setattr(agent_process, 'identity', lambda pid: 'x')
    monkeypatch.setattr(agent_state.codex_daemon, 'threads', lambda: [{'id': 't1'}])
    monkeypatch.setattr(agent_state.codex_daemon, 'match', lambda *args: {'id': 't1'})
    monkeypatch.setattr(agent_state.codex_daemon, 'state', lambda thread: 'waiting')
    monkeypatch.setattr(agent_state.codex_daemon, 'waiting_on', lambda thread: 'permission')


@pytest.mark.asyncio
async def test_a_tick_over_an_ended_session_does_not_bring_its_folder_back(rt):
    add(rt, 'boss')
    add(rt, 'kid', parent='boss')
    add(rt, 'far', parent='boss', kind='ssh')
    for name in ('boss', 'kid', 'far'):  # still in the hub's snapshot
        end(name)
    await rt.hub.tick()
    assert [n for n in ('boss', 'kid', 'far') if folder_exists(n)] == []


@pytest.mark.asyncio
async def test_a_dead_agents_cleanup_does_not_bring_an_ended_sessions_folder_back(rt, monkeypatch):
    add(rt, 'kid')
    dead_agent(rt, 'kid')
    end_before_lock(monkeypatch, rt, 'kid')
    await rt.hub.tick()
    assert not folder_exists('kid') and rt.hub.status('kid')['agents'] == []


@pytest.mark.asyncio
async def test_a_codex_daemon_record_does_not_bring_an_ended_sessions_folder_back(rt, monkeypatch, codex):
    add(rt, 'kid')
    store.ensure_uid('kid', create=True)
    end_before_lock(monkeypatch, rt, 'kid')
    await rt.hub.tick()
    assert not folder_exists('kid')


@pytest.mark.asyncio
async def test_a_codex_session_without_hooks_or_a_folder_still_gets_its_daemon_records(rt, codex):
    add(rt, 'kid')
    await rt.hub.tick()
    await rt.hub.tick()
    assert agent_state.read_prompt('kid', '0')['type'] == 'permission'
    assert Path(agent_state._agents_dir('kid'), '0.json').exists()


def test_reading_the_uid_of_a_session_that_ends_meanwhile_gives_none(rt, monkeypatch):
    add(rt, 'kid')
    store.ensure_uid('kid', create=True)
    end_before_lock(monkeypatch, rt, 'kid')
    assert store.ensure_uid('kid') == '' and not folder_exists('kid')


@pytest.mark.asyncio
async def test_an_attention_change_queued_before_a_kill_does_not_bring_the_folder_back(rt, capsys):
    add(rt, 'kid')
    store.ensure_uid('kid', create=True)
    rt.hub._attention_writes = {'kid': [lambda r: {**r, 'marks': {'report': 1}}]}
    end('kid')
    del rt.sessions['kid']
    await rt.hub.tick()
    assert not folder_exists('kid') and 'attention' not in capsys.readouterr().out


@pytest.mark.asyncio
async def test_an_event_for_a_parent_that_ends_during_the_tick_does_not_bring_its_folder_back(rt, monkeypatch):
    add(rt, 'boss')
    add(rt, 'kid', parent='boss')
    await rt.hub.tick()
    event(rt, 'kid', 'SessionStart')  # its first hook: a child_started event for boss
    valid = store.link_valid

    def ends_after_the_check(meta):
        found = valid(meta)
        if found and any(f.function == '_log_started' for f in inspect.stack()):
            end('boss')
        return found
    monkeypatch.setattr(store, 'link_valid', ends_after_the_check)
    await rt.hub.tick()
    assert Path(store.state_dir(), 'ended-boss').exists() and not folder_exists('boss')


# --- a remote session's context level comes from the gateway's settings -------------------------------------

def _summary(context, model='claude-sonnet-4-6', **extra):
    """A usage summary as a helper sends it: levelled with the default thresholds, or not at all."""
    return {'context': context, 'model': model, 'totals': {'input': 0, 'output': 0, 'read': 0, 'write_5m': 0, 'write_1h': 0},
            'models': {}, 'cost': None, 'ttl': None, 'last_at': None, **extra}


def _far(rt, summary, name='far', parent=''):
    if name not in rt.sessions:
        add(rt, name, parent=parent, kind='remote')
    rt.remote_states[name] = {'state': 'working', 'agents': [], 'usage': summary}


@pytest.mark.asyncio
@pytest.mark.parametrize('sent', [{'level': None, 'pct': 25}, {}])
async def test_a_remote_session_is_levelled_by_the_gateways_thresholds(rt, tmp_path, sent):
    (tmp_path / 'config.toml').write_text('[sessions]\ncontext_warn_tokens = 40000\ncontext_high_tokens = 90000\n'
                                          'context_window = "500000"\n')
    _far(rt, _summary(50_000, **sent))
    await rt.hub.tick()
    usage = rt.hub.nodes['far']['usage']
    assert (usage['level'], usage['pct']) == ('warn', 10)


@pytest.mark.asyncio
async def test_a_remote_sessions_launch_model_sets_its_window(rt):
    _far(rt, _summary(100_000, level=None, pct=50))
    store.write_launch('far', {'agent': 'claude', 'model': 'claude-sonnet-4-6[1m]'})
    await rt.hub.tick()
    assert rt.hub.nodes['far']['usage']['pct'] == 10


@pytest.mark.asyncio
async def test_a_remote_summary_without_a_context_is_left_alone(rt):
    _far(rt, {'model': 'claude-sonnet-4-6'})
    await rt.hub.tick()
    assert rt.hub.nodes['far']['usage']['level'] is None


@pytest.mark.asyncio
async def test_a_remote_sessions_status_carries_the_usage_of_its_node(rt, tmp_path, monkeypatch):
    from devbox.runtime import provider_models
    (tmp_path / 'config.toml').write_text('[sessions]\ncontext_warn_tokens = 40000\n')
    _far(rt, _summary(50_000, level=None, pct=25))
    rt.sessions['far']['provider'] = _provider_record('a', 'm')
    monkeypatch.setattr(status_hub.providers, 'load', lambda: {'a': {'anthropic_url': 'https://x.example.com', 'models': 'opencode'}})
    monkeypatch.setattr(provider_models, 'fresh', lambda ident, conf, target=None: True)
    monkeypatch.setattr(provider_models, 'cached', lambda *a: {'context': 1_000_000, 'billing': 'subscription'})
    await rt.hub.tick()
    usage = rt.status('far')['usage']
    assert (usage['level'], usage['pct'], usage['window']) == ('warn', 5, 1_000_000)
    assert status_hub.usage_chip(usage) == rt.hub.nodes['far']['usage']


@pytest.mark.asyncio
async def test_a_remote_child_out_of_reach_is_not_named_for_context_high_again(rt):
    add(rt, 'pm')
    add(rt, 'sub-pm', parent='pm:0', kind='remote')
    add(rt, 'leaf', parent='sub-pm:0')
    _far(rt, _summary(1_000), name='sub-pm')
    await rt.hub.tick()
    _far(rt, _summary(900_000), name='sub-pm')
    await rt.hub.tick()
    rt.remote_states['sub-pm'] = {'state': 'unavailable', 'agents': []}
    await rt.hub.tick()
    _far(rt, _summary(900_000), name='sub-pm')
    await rt.hub.tick()
    assert [e['child'] for e in events.read('pm', 'context_high')] == ['sub-pm']


@pytest.mark.asyncio
async def test_a_remote_codex_session_is_measured_against_the_window_it_reported(rt, tmp_path):
    (tmp_path / 'config.toml').write_text('[sessions]\ncontext_warn_tokens = 40000\ncontext_window = "500000"\n')
    _far(rt, _summary(129_200, model='gpt-5.5', agent='codex', window=258_400))
    await rt.hub.tick()
    usage = rt.hub.nodes['far']['usage']
    assert (usage['level'], usage['pct'], usage['window'], usage['agent']) == ('warn', 50, 258_400, 'codex')
    assert 'billing' not in usage


def _spending(model, agent='claude'):
    totals = {'input': 1, 'output': 1, 'read': 0, 'write_5m': 0, 'write_1h': 0}
    summary = {'context': 100, 'model': model, 'totals': totals, 'cost': None, 'pct': 1, 'level': None,
               'models': {model: {'totals': totals, 'cost': None}}}
    return {**summary, 'agent': 'codex', 'window': None} if agent == 'codex' else summary


@pytest.mark.asyncio
async def test_a_node_names_the_model_it_runs_on_now_else_its_launch_model(rt, monkeypatch):
    from devbox import usage
    from devbox.runtime import provider_models
    agents = {'plan': 'claude', 'fresh': 'claude', 'cdx': 'codex', 'ogo': 'claude', 'ended': '', 'shell': '', 'mute': 'claude',
              'other': 'codex'}
    spent = {'plan': _spending('claude-opus-5-5'), 'cdx': _spending('gpt-5.5', 'codex')}
    for name in agents:
        add(rt, name)
    rt.sessions['ogo']['provider'] = _provider_record('ogo', 'glm-5.3')
    for name, launched in (('plan', 'claude-sonnet-5'), ('fresh', 'opus[1m]'), ('ended', 'haiku'), ('other', 'opus')):
        store.write_launch(name, {'agent': 'claude', 'model': launched})
    monkeypatch.setattr(status_hub.agent_state, 'session_status', lambda name, *a, **k: {
        'state': 'idle', 'name': name,
        'agents': [{'agent': agents[name], 'session_id': name, 'updated_at': 1}] if agents[name] else []})
    monkeypatch.setattr(usage, 'for_status', lambda status, *a, **k: spent.get(status['name']))
    monkeypatch.setattr(status_hub.providers, 'load', lambda: {'ogo': {'label': 'OpenCode Go'}})
    monkeypatch.setattr(provider_models, 'fresh', lambda ident, conf, target=None: True)
    await rt.hub.tick()
    models = {name: rt.hub.nodes[name]['model'] for name in agents}
    assert models == {
        'plan': {'id': 'claude-opus-5-5', 'via': 'Claude plan'},
        'fresh': {'id': 'opus[1m]', 'via': 'Claude plan'},
        'cdx': {'id': 'gpt-5.5', 'via': 'Codex plan'},
        'ogo': {'id': 'glm-5.3', 'via': 'OpenCode Go'},
        'ended': {'id': 'haiku', 'via': 'Claude plan'},
        'shell': None, 'mute': None,
        'other': None,  # a Claude launch model doesn't name the Codex now running there
    }
    spent['plan'] = _spending('claude-fable-5-2')
    await rt.hub.tick()
    assert rt.hub.nodes['plan']['model'] == {'id': 'claude-fable-5-2', 'via': 'Claude plan'}
    from devbox.gateway import server
    assert server.public_entry(rt, 'plan')['model'] == rt.hub.nodes['plan']['model']
