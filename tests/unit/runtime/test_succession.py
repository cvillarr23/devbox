"""Session succession: `devbox succeed` hands a session and its children over to a fresh successor (#516)."""
import asyncio

import pytest
from aiohttp.test_utils import TestClient, TestServer

from devbox.store import devbox_store as store
from devbox.store import events
from devbox.messaging import message_router
from devbox.messaging import messages
from devbox.widgets import widgets
from devbox.runtime import runtime
from devbox.runtime import succession
from devbox.gateway import server

KIDS = ['kid1', 'kid2', 'kid3', 'kid4', 'kid5']


def _entry(state, name, port):
    return {'name': name, 'port': port, 'connection': 'connected', 'environment': 'local',
            'target': {'type': 'local'}, 'cwd': str(state), 'started_at': 1}


def _runtime(state, monkeypatch, *names, started=()):
    """A runtime with NAMES live and local. Spawns register the session without zellij; a session in
    STARTED (a mutable set) reports one agent, every other none."""
    rt = runtime.Runtime()
    for port, name in enumerate(names, 7690):
        rt.sessions[name] = _entry(state, name, port)
        store.update_meta(name, {})
    rt.save()
    prompts, specs = {}, {}

    async def ensure(name, target='local', cwd='', **_):
        rt.sessions[name] = _entry(state, name, 7690 + len(rt.sessions))
        store.update_meta(name, {})

    async def start_agent(name, spec, prompt, key=None):
        prompts[name], specs[name] = prompt, spec

    async def no_zellij(*a, **k):
        return ''

    monkeypatch.setattr(rt, 'ensure', ensure)
    monkeypatch.setattr(rt, '_start_agent', start_agent)
    monkeypatch.setattr(runtime.environments, 'run', no_zellij)
    monkeypatch.setattr(rt, 'status', lambda name: {'state': 'working' if name in started else 'idle', 'connection': 'connected',
                                                    'agents': [{'pane': '0', 'agent': 'claude', 'state': 'working'}] if name in started else []})
    monkeypatch.setattr(succession, 'POLL_SECONDS', 0.01)
    rt.prompts, rt.specs = prompts, specs
    return rt


def _pm_with_children(state, monkeypatch, started=(), parent=None):
    names = (*([parent] if parent else []), 'pm', *KIDS)
    rt = _runtime(state, monkeypatch, *names, started=started)
    if parent:
        store.set_parent('pm', parent + ':0')
    for kid in KIDS:
        store.set_parent(kid, 'pm:0')
    widgets.set_items('pm', 'status', [{'id': widgets.STATUS_ID, 'goal': 'Ship the epic', 'state': 'two PRs open', 'next': 'merge'}],
                      widgets.actor('pm'))
    return rt


async def _drain(rt):
    while rt._deferred:
        await asyncio.gather(*list(rt._deferred), return_exceptions=True)


@pytest.mark.asyncio
async def test_a_pm_with_five_children_hands_them_all_to_its_successor_and_ends(state, monkeypatch):
    started = set()
    rt = _pm_with_children(state, monkeypatch, started)
    result = await succession.succeed(rt, 'pm', {'timeout': 5})
    heir = result['successor']
    assert heir == 'pm-2' and result['moved'] == KIDS and result['failed'] == []
    assert sorted(store.children(heir)) == KIDS and store.children('pm') == []
    for kid in KIDS:
        [event] = [e for e in events.read(kid, 'membership') if e['action'] == 'reparented']
        assert (event['via'], event['from'], event['to'], event['actor']) == ('succession', 'pm', heir, 'pm')
        assert message_router._targets(rt, kid, None, 'parent') == [(heir, None)]  # `devbox-msg send parent`
    assert 'pm' in rt.sessions  # still waiting for the successor to start
    started.add(heir)
    await _drain(rt)
    assert 'pm' not in rt.sessions and heir in rt.sessions
    assert any(p.name.startswith('pm-') for p in (state / 'state' / 'sessions' / '.archive').iterdir())
    assert 'pm' not in rt.succeeding


@pytest.mark.asyncio
async def test_the_successor_starts_beside_the_old_session_with_a_hand_off_document(state, monkeypatch):
    rt = _pm_with_children(state, monkeypatch, parent='wm')
    result = await succession.succeed(rt, 'pm', {'notes': 'Watch the flaky test.', 'timeout': 5})
    heir = result['successor']
    assert store.read_meta(heir)['parent'] == 'wm:0' and result['parent'] == 'wm:0'
    assert rt.sessions[heir]['cwd'] == rt.sessions['pm']['cwd']
    assert rt.specs[heir]['permission_mode'] == 'auto'
    prompt = rt.prompts[heir]
    assert 'taking over from devbox session `pm`' in prompt and 'Ship the epic' in prompt
    assert 'kid3' in prompt and 'Watch the flaky test.' in prompt and 'devbox handoff show' in prompt
    assert 'devbox prompts' in prompt and 'PR state' in prompt
    status = widgets.read(heir, 'status')['items'][0]
    assert (status['goal'], status['next']) == ('Ship the epic', 'merge')
    assert any('Took over from pm' in e.get('text', '') for e in widgets.read(heir, 'journal')['items'])


@pytest.mark.asyncio
async def test_a_top_level_session_gets_a_top_level_successor_past_the_spawn_limit(state, monkeypatch):
    monkeypatch.setenv('DEVBOX_SPAWN_LIMIT', '1')
    rt = _runtime(state, monkeypatch, 'wm', 'pm')
    store.set_parent('pm', 'wm')
    heir = (await succession.succeed(rt, 'pm', {'timeout': 5}))['successor']
    assert store.read_meta(heir)['parent'] == 'wm'  # wm has pm too: one over the limit until pm ends
    rt2 = _runtime(state, monkeypatch, 'solo')
    heir2 = (await succession.succeed(rt2, 'solo', {'timeout': 5, 'name': 'solo-next'}))['successor']
    assert heir2 == 'solo-next' and store.read_meta(heir2)['parent'] == ''


@pytest.mark.asyncio
async def test_messages_to_the_ended_session_reach_its_successor_but_not_a_reused_name(state, monkeypatch):
    started = set()
    rt = _pm_with_children(state, monkeypatch, started)
    heir = (await succession.succeed(rt, 'pm', {'timeout': 5}))['successor']
    started.add(heir)
    await _drain(rt)
    assert message_router._targets(rt, 'kid1', None, 'pm:0') == [(heir, '0')]  # pm's pane means nothing in the heir: its agent's
    assert store.successor_of('pm', rt.sessions) == heir
    import shutil
    shutil.rmtree(store.session_dir(heir))  # heir ended, and a new session takes its name
    store.update_meta(heir, {})
    assert store.successor_of('pm', set(rt.sessions)) is None


def test_a_chain_of_successions_is_followed_to_the_live_end(state):
    for name in ('a', 'b', 'c'):
        store.update_meta(name, {})
    store.record_succession('a', 'b')
    store.record_succession('b', 'c')
    assert store.successor_of('a', {'c'}) == 'c'
    assert store.successor_of('c', {'c'}) is None
    assert store.successor_of('a', set()) is None


@pytest.mark.asyncio
async def test_needs_and_unread_messages_move_to_the_successor_when_the_old_session_ends(state, monkeypatch):
    started = set()
    rt = _pm_with_children(state, monkeypatch, started)
    widgets.patch('pm', 'needs', [{'op': 'add', 'fields': {'text': 'Approve the migration'}}], widgets.actor('pm'))
    messages.deliver('pm', {'session': 'kid1', 'pane': None}, None, 'done', 'kid1 is finished')
    heir = (await succession.succeed(rt, 'pm', {'timeout': 5}))['successor']
    started.add(heir)
    await _drain(rt)
    assert [i['text'] for i in widgets.read(heir, 'needs')['items'] if i['state'] == 'open'] == ['Approve the migration']
    [forwarded] = messages.inbox(heir, unread=True)
    assert forwarded['body'] == '(forwarded from pm) kid1 is finished' and forwarded['from']['session'] == 'kid1'


@pytest.mark.asyncio
async def test_the_old_session_ends_after_the_timeout_when_the_successor_never_starts(state, monkeypatch):
    rt = _pm_with_children(state, monkeypatch)
    heir = (await succession.succeed(rt, 'pm', {'timeout': 0.05}))['successor']
    await _drain(rt)
    assert 'pm' not in rt.sessions and heir in rt.sessions
    assert sorted(store.children(heir)) == KIDS


@pytest.mark.asyncio
async def test_the_old_session_keeps_running_when_the_successor_ends_before_it_starts(state, monkeypatch):
    rt = _pm_with_children(state, monkeypatch)
    heir = (await succession.succeed(rt, 'pm', {'timeout': 5}))['successor']
    await rt.kill(heir)
    await _drain(rt)
    assert 'pm' in rt.sessions and 'pm' not in rt.succeeding
    assert any('ended before it started' in m['body'] for m in messages.inbox('pm', unread=True))


@pytest.mark.asyncio
async def test_a_failed_spawn_moves_nothing_and_a_second_hand_over_is_refused(state, monkeypatch):
    rt = _pm_with_children(state, monkeypatch)

    async def broken(name, spec, prompt, key=None):
        raise RuntimeError('agent would not start')
    monkeypatch.setattr(rt, '_start_agent', broken)
    with pytest.raises(RuntimeError):
        await succession.succeed(rt, 'pm', {'timeout': 5})
    assert sorted(store.children('pm')) == KIDS and store.successions() == {} and 'pm' not in rt.succeeding
    rt.succeeding.add('pm')
    with pytest.raises(ValueError, match='already handing over'):
        await succession.succeed(rt, 'pm', {'timeout': 5})


@pytest.mark.asyncio
async def test_a_scratch_shell_and_a_bad_timeout_are_refused(state, monkeypatch):
    rt = _runtime(state, monkeypatch, 'pm', 'pm-sh')
    store.update_meta('pm-sh', {'kind': 'shell', 'parent': 'pm'})
    with pytest.raises(ValueError, match='scratch shell'):
        await succession.succeed(rt, 'pm-sh', {})
    with pytest.raises(ValueError, match='timeout'):
        await succession.succeed(rt, 'pm', {'timeout': 0})


@pytest.mark.asyncio
async def test_a_session_whose_environment_was_retargeted_is_refused(state, monkeypatch):
    rt = _pm_with_children(state, monkeypatch)
    rt.sessions['pm']['target'] = {'type': 'ssh', 'host': 'old-host'}
    with pytest.raises(ValueError, match='points elsewhere'):
        await succession.succeed(rt, 'pm', {'timeout': 5})
    assert sorted(store.children('pm')) == KIDS and 'pm' not in rt.succeeding


def test_successor_names_count_up_from_the_base_name():
    assert succession.successor_name('pm-web', set()) == 'pm-web-2'
    assert succession.successor_name('pm-web-2', set()) == 'pm-web-3'
    assert succession.successor_name('pm-web', {'pm-web-2'}) == 'pm-web-3'


@pytest.mark.asyncio
async def test_the_old_page_redirects_and_its_api_names_the_successor(state, monkeypatch):
    started = set()
    rt = _pm_with_children(state, monkeypatch, started)
    heir = (await succession.succeed(rt, 'pm', {'timeout': 5}))['successor']
    started.add(heir)
    await _drain(rt)
    app = server.create_app(rt)
    async with TestClient(TestServer(app)) as client:
        auth = {'Authorization': 'Bearer ' + app['token']}
        r = await client.get('/view/pm', headers=auth, allow_redirects=False)
        assert r.status == 302 and r.headers['Location'] == '/view/' + heir
        r = await client.get('/mobile/pm', headers=auth, allow_redirects=False)
        assert r.status == 302 and r.headers['Location'] == '/mobile/' + heir
        r = await client.get('/api/sessions/pm/status', headers=auth)
        assert r.status == 404 and (await r.json())['successor'] == heir
        assert (await client.get('/view/nobody', headers=auth, allow_redirects=False)).status == 404
