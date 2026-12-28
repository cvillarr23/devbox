"""A kill moves the session's folder to the archive. Nothing that was under way may bring it back.

Each test ends the session at a fixed point of the code under test, so none depends on timing."""
import threading
from pathlib import Path

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer

from devbox.agents import pane_input
from devbox.gateway import server
from devbox.messaging import hook_context, messages
from devbox.runtime import runtime, spawn
from devbox.store import counter_spool, events
from devbox.agents import agent_state
from devbox.store import devbox_store as store
from devbox.widgets import widgets

PM = {'session': 'pm', 'pane': None}
IDLE = {'state': 'idle', 'agents': [{'pane': '0', 'agent': 'claude', 'state': 'idle'}]}


@pytest.fixture
def rt(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_CONFIG', str(tmp_path / 'config.toml'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    monkeypatch.setenv('DEVBOX_SOCKET', str(tmp_path / 'control.sock'))
    (tmp_path / 'config.toml').write_text('[messages]\nnudge_after = 0\nbatch_window = 0\n')
    instance = runtime.Runtime()
    for port, name in enumerate(('kid', 'other'), 7690):
        instance.sessions[name] = {'name': name, 'port': port, 'connection': 'connected', 'environment': 'local',
                                   'target': {'type': 'local'}, 'cwd': '/', 'started_at': 1}
        store.ensure_uid(name, create=True)
    return instance


def folder(name='kid'):
    return Path(store.session_dir(name))


def end(rt, name='kid'):
    """What a kill does last: drop the session and move its folder away."""
    rt.sessions.pop(name, None)
    if folder(name).exists():
        folder(name).rename(folder(name).parent.parent / ('ended-' + name))


@pytest.fixture
def end_before_lock(rt, monkeypatch):
    """End kid at the last moment: as someone is about to take its session lock."""
    real = store._locked

    def locked(name, *args, **kwargs):
        if name == 'kid':
            end(rt)
        return real(name, *args, **kwargs)
    monkeypatch.setattr(store, '_locked', locked)


def gone(call):
    """CALL's result, or None when it reports the missing folder."""
    try:
        return call()
    except FileNotFoundError:
        return None


@pytest.mark.parametrize('call,result', [
    (lambda: agent_state.record_agent_event('kid', '0', 'claude', {'hook_event_name': 'SessionEnd'}, 1), None),
    (lambda: agent_state.record_agent_event('kid', '0', 'claude', {'hook_event_name': 'PreToolUse', 'tool_name': 'Bash'}, 1), None),
    (lambda: agent_state.record_hook_signal('kid', '0', 'claude', {'hook_event_name': 'PreCompact', 'trigger': 'auto'}), None),
    (lambda: counter_spool.append('kid', 'agent.compact'), None),
    (lambda: hook_context.start_cursor('kid'), None),
    (lambda: hook_context.spawn_seconds('kid'), None),
    (lambda: messages.ack('kid'), []),
    (lambda: widgets.read('kid', 'needs')['items'], []),
    (lambda: widgets.read('kid', 'journal')['items'], []),
    (lambda: events.read('kid'), []),
    (lambda: messages._log_wake('kid', [], 1), None),
    (lambda: store.take_typing('kid', 'tab'), None),
    (lambda: store.release_typing('kid', 'tab'), False),
], ids=['session-end', 'tool-hook', 'signal', 'counter', 'cursor', 'spawn-time', 'ack', 'items', 'log', 'events', 'wake-log',
        'typing', 'typing-release'])
def test_a_call_under_way_leaves_the_ended_sessions_folder_gone(end_before_lock, monkeypatch, call, result):
    monkeypatch.setattr(messages, '_first_wake', lambda items, now: now)
    assert gone(call) == result
    assert not folder().exists()


def test_a_mirror_read_leaves_the_folder_gone(end_before_lock):
    """mirror_for checks for the folder first, and the kill lands after that check."""
    assert hook_context.mirror_for('kid')['needs'] == []
    assert not folder().exists()


def test_a_line_for_an_ended_session_is_not_typed(rt, monkeypatch):
    monkeypatch.setattr(pane_input, 'attached', lambda session: pytest.fail('typed'))
    end(rt)
    assert pane_input.type_line('kid', '0', 'hello') is False
    assert not folder().exists()


def test_a_nudge_skips_a_session_that_ends_and_still_reaches_the_next(rt, monkeypatch):
    typed, done = [], threading.Event()

    def status(name):
        if name == 'kid':
            end(rt)
        return IDLE

    def type_line(session, pane, line):
        typed.append(session)
        done.set()
        return True
    monkeypatch.setattr(rt, 'status', status)
    monkeypatch.setattr(pane_input, 'type_line', type_line)
    for name in ('kid', 'other'):
        messages.deliver(name, PM, None, 'question', 'q', urgent=True)
    rt._nudge_local()
    assert done.wait(5) and typed == ['other']
    assert not folder().exists()


def test_a_nudge_that_fails_because_the_session_ended_leaves_the_folder_gone(rt):
    ident = messages.deliver('kid', PM, None, 'question', 'q', urgent=True)
    messages._type_nudge(lambda *args: end(rt), 'kid', '0', 'line', [ident], 1)  # typed: nothing to undo
    messages._type_nudge(lambda *args: False, 'kid', '0', 'line', [ident], 1)
    assert not folder().exists()


@pytest.mark.asyncio
async def test_a_digest_skips_a_pm_that_ends_and_still_reaches_the_next(rt, monkeypatch):
    def digest_due(name, *args):
        if name == 'kid':
            end(rt)
        return 'news', False, [], {}
    monkeypatch.setattr(messages, 'digest_due', digest_due)
    rt.hub.nodes = {name: {'children': ['c'], 'prompts': []} for name in ('kid', 'other')}
    await rt.send_digests()
    assert [m['body'] for m in messages.inbox('other')] == ['news']
    assert not folder().exists()


@pytest.mark.asyncio
async def test_a_digest_built_while_the_pm_ends_leaves_the_folder_gone(rt, end_before_lock):
    messages._set_digest_cursor('kid', 0, None)
    (folder() / events.FILE).write_text('{"at": 1, "type": "child_ended", "child": "c"}\n')
    rt.hub.nodes = {'kid': {'children': ['c'], 'prompts': []}, 'c': {'children': [], 'prompts': []}}
    await rt.send_digests()
    assert 'kid' not in rt.sessions and not folder().exists()


def test_the_trust_watcher_leaves_the_folder_gone(end_before_lock, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(spawn, 'live_sessions', lambda env=None: ['kid'])
    monkeypatch.setattr(spawn.pane_input, 'dump_screen', lambda session, pane: 'the dialog')
    monkeypatch.setattr(spawn.prompt_templates, 'signature_matches', lambda *args: True)
    spawn._watch_trust('kid', '/w', sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0])
    assert not folder().exists()


@pytest_asyncio.fixture
async def http(rt):
    app = server.create_app(rt)
    async with TestClient(TestServer(app), headers={'Authorization': 'Bearer ' + app['token']}) as client:
        client.origin = {'Origin': 'http://%s:%s' % (client.server.host, client.server.port)}
        yield client


def end_after(monkeypatch, rt, function):
    """End kid as soon as the typing route's call to store.FUNCTION has returned."""
    real = getattr(store, function)

    def wrapped(*args):
        result = real(*args)
        end(rt)
        return result
    monkeypatch.setattr(store, function, wrapped)


@pytest.mark.asyncio
@pytest.mark.parametrize('ends_after,status', [('typing_holders', 404), ('take_typing', 200)])
async def test_typing_into_a_session_that_ends_leaves_the_folder_gone(rt, http, monkeypatch, ends_after, status):
    end_after(monkeypatch, rt, ends_after)
    res = await http.post('/api/sessions/kid/typing', json={'holder': 'tab'}, headers=http.origin)
    assert res.status == status
    assert not folder().exists()


# --- the folder is made whenever a session starts or comes back, since hooks never make it ---

class _Remote:
    """A target whose helper answers everything, except the operations named in `failing`."""
    features = frozenset()

    def __init__(self, config):
        self.operations, self.failing = [], set()

    async def connect(self):
        pass

    async def call(self, request, timeout=15):
        self.operations.append(request['operation'])
        if request['operation'] in self.failing:
            raise RuntimeError('refused')
        return {'cwd': '/w', 'states': {'new': {'state': 'idle', 'agents': []}}, 'requests': []}

    async def close(self):
        pass


@pytest.fixture
def terminal(rt, monkeypatch):
    """The start of a session's terminal process, which fails: whether the session had its folder by then."""
    seen = []

    async def process(*command, **kwargs):
        seen.append(folder('new').is_dir() and bool(store.read_meta('new')['uid']))
        raise OSError('no terminal in this test')

    async def resolve(config):
        return config
    monkeypatch.setattr(runtime, 'Remote', _Remote)
    monkeypatch.setattr(runtime.environments, 'resolve', resolve)
    monkeypatch.setattr(runtime.asyncio, 'create_subprocess_exec', process)
    monkeypatch.setattr(rt, 'RESTORE_BACKOFF', ())
    return seen


def known_without_a_folder(rt, kind, cwd):
    """`new` as an earlier gateway left it: in runtime.json, with nothing written in its folder yet."""
    rt.targets = {'here': {'type': kind}}
    rt.sessions['new'] = {'name': 'new', 'port': 7699, 'connection': 'disconnected', 'environment': 'here',
                          'target': {'type': kind}, 'cwd': cwd, 'started_at': 1}


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['local', 'ssh'])
@pytest.mark.parametrize('how', ['start', 'reconnect', 'restore'])
async def test_a_session_has_its_folder_before_its_terminal_starts(rt, tmp_path, terminal, kind, how):
    known_without_a_folder(rt, kind, str(tmp_path))
    if how == 'restore':  # what a gateway restart, so an upgrade, runs
        rt.to_restore = ['new']
        await rt.restore()
        if kind == 'ssh':
            await rt._restore_tasks['new']
    else:
        if how == 'start':
            rt.sessions.pop('new')
        with pytest.raises(OSError, match='no terminal'):
            await rt.ensure('new', 'here', str(tmp_path))
    assert terminal == [True]


@pytest.mark.asyncio
async def test_a_target_gets_the_meta_that_makes_its_folder_before_the_agent_resumes(rt, tmp_path, terminal, monkeypatch):
    remote = _Remote({})
    monkeypatch.setattr(runtime, 'Remote', lambda config: remote)
    known_without_a_folder(rt, 'ssh', str(tmp_path))
    with pytest.raises(OSError, match='no terminal'):
        await rt.ensure('new', 'here', '/w', restoring=True)
    assert remote.operations.index('meta') < remote.operations.index('ensure-session')


@pytest.mark.asyncio
async def test_the_next_poll_resends_a_meta_the_target_refused(rt):
    remote = rt.remotes['other'] = _Remote({})
    remote.failing = {'meta'}
    with pytest.raises(RuntimeError, match='refused'):
        await rt.sync_meta('other')
    remote.failing = set()
    await rt._poll_remote('other', remote)
    assert remote.operations[:2] == ['meta', 'meta']
