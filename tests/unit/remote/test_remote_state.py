"""A remote (workers pod) session: the gateway's meta.json is mirrored to the helper's state,
and the helper nudges its idle agents. The fake target runs the real helper (remote.rpc)
against a second state directory."""
import asyncio
import functools
import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.store import devbox_store as store
from devbox.messaging import messages
from devbox.agents import pane_input
from devbox.install import release
from devbox.remote import remote
from devbox.runtime import runtime


class FakeTarget:
    """Answers Runtime's remote calls with the helper, using the workers' state directory."""

    def __init__(self, gateway_dir, workers_dir):
        self.gateway_dir, self.workers_dir = gateway_dir, workers_dir
        self.operations = []
        self.requests = []
        self.features = frozenset(release.FEATURES)

    def on_workers(self, fn, *args):
        os.environ['DEVBOX_STATE_DIR'] = str(self.workers_dir)
        try:
            return fn(*args)
        finally:
            os.environ['DEVBOX_STATE_DIR'] = str(self.gateway_dir)

    async def call(self, request, timeout=15):
        self.operations.append(request['operation'])
        self.requests.append(request)
        return self.on_workers(remote.rpc, request)


@pytest.fixture
def pods(tmp_path, monkeypatch):
    gateway, workers = tmp_path / 'gateway', tmp_path / 'workers'
    gateway.mkdir(), workers.mkdir()
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(gateway))
    monkeypatch.setenv('DEVBOX_CONFIG', str(tmp_path / 'config.toml'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    rt = runtime.Runtime()
    rt.sessions['child'] = {'name': 'child', 'port': 7690, 'connection': 'connected', 'environment': 'remote',
                            'target': {'type': 'remote'}, 'cwd': '/', 'started_at': 1}
    target = FakeTarget(gateway, workers)
    rt.remotes['child'] = target
    return rt, target


def workers_meta(target, name='child'):
    return target.on_workers(store.read_meta, name)


@pytest.mark.asyncio
async def test_meta_is_mirrored_to_the_target_and_follows_every_update(pods):
    rt, target = pods
    assert workers_meta(target)['parent'] == ''
    store.update_meta('child', {'parent': 'pm:2', 'title': 'Fix it'})
    await rt.sync_meta('child')
    assert workers_meta(target)['parent'] == 'pm:2'
    assert workers_meta(target)['title'] == 'Fix it'
    # Unchanged meta is not sent again; a messages setting is.
    await rt.sync_meta('child')
    assert target.operations == ['meta']
    store.update_meta('child', {'messages': {'nudge': ['update']}})
    await rt.sync_meta('child')
    assert workers_meta(target)['messages'] == {'nudge': ['update']}


@pytest.mark.asyncio
async def test_poll_pushes_meta_changes_made_after_connect(pods):
    rt, target = pods
    store.update_meta('child', {'color': '#112233'})
    target.call = _with_snapshot(target)
    await rt._poll_remote('child', target)
    assert workers_meta(target)['color'] == '#112233'


def _with_snapshot(target):
    original = target.call

    async def call(request):
        if request['operation'] == 'snapshot':
            return {'states': {'child': {'state': 'idle', 'agents': []}}, 'requests': []}
        return await original(request)
    return call


def _agent(target, agent, state='idle', pane='3'):
    path = Path(target.workers_dir) / 'sessions/child/agents'
    target.on_workers(lambda: None)
    path.mkdir(parents=True, exist_ok=True)
    (path / (pane + '.json')).write_text(json.dumps(
        {'agent': agent, 'state': state, 'pid': os.getpid(), 'since': time.time(), 'updated_at': time.time()}))


def _urgent_message(target, kind='review', urgent=True):
    return target.on_workers(lambda: remote.rpc(
        {'operation': 'deliver', 'session': 'child', 'from': {'session': 'pm', 'pane': '2'}, 'pane': None,
         'kind': kind, 'body': 'please look', 'urgent': urgent}))


def _snapshot(target):
    return target.on_workers(lambda: remote.rpc({'operation': 'snapshot', 'sessions': ['child']}))


def _typed(monkeypatch, results=(True,)):
    calls, done = [], threading.Event()
    answers = list(results)

    def type_line(session, pane, text):
        calls.append((session, pane, text))
        done.set()
        return answers.pop(0) if answers else True
    monkeypatch.setattr(pane_input, 'type_line', type_line)
    return calls, done


@pytest.fixture
def instant(tmp_path):
    (tmp_path / 'config.toml').write_text('[messages]\nnudge_after = 0\nbatch_window = 0\n')


@pytest.mark.parametrize('agent', ['claude', 'codex'])
@pytest.mark.parametrize('kind,urgent', [('review', True), ('question', True), ('blocker', True), ('contract', True),
                                         ('update', True)])
def test_idle_remote_agent_is_nudged_about_urgent_mail(pods, instant, monkeypatch, agent, kind, urgent):
    rt, target = pods
    calls, done = _typed(monkeypatch)
    _agent(target, agent)
    _urgent_message(target, kind, urgent)
    state = _snapshot(target)['states']['child']
    assert state['unread'] == 1
    assert done.wait(5)
    assert calls == [('child', '3', '1 devbox message from pm (%s)' % kind)]


def test_busy_agent_and_quiet_mail_are_not_nudged(pods, instant, monkeypatch):
    rt, target = pods
    calls, done = _typed(monkeypatch)
    _agent(target, 'claude', state='working')
    _urgent_message(target, 'review')
    _urgent_message(target, 'update', urgent=False)
    _snapshot(target)
    assert not done.wait(.5)


def test_the_deliver_operation_stores_the_envelope_refs_and_rollup(pods):
    rt, target = pods
    assert 'envelope' in release.FEATURES
    target.on_workers(lambda: remote.rpc(
        {'operation': 'deliver', 'session': 'child', 'from': {'session': 'devbox'}, 'pane': None, 'kind': 'update',
         'body': 'finished: a', 'urgent': True, 'refs': {'children': ['a']}, 'rollup': [4, 7]}))
    [message] = target.on_workers(lambda: messages.inbox('child'))
    assert (message['refs'], message['rollup']) == ({'children': ['a']}, [4, 7])


def test_failed_typing_is_retried(pods, instant, monkeypatch):
    rt, target = pods
    calls, done = _typed(monkeypatch, results=(False, True))
    monkeypatch.setattr(messages, 'NUDGE_RETRY', 0)
    _agent(target, 'claude')
    _urgent_message(target, 'blocker')
    # The nudge thread outlives a snapshot, so stay on the workers' state for this test.
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(target.workers_dir))
    remote.rpc({'operation': 'snapshot', 'sessions': ['child']})
    assert done.wait(5)
    for _ in range(50):
        if len(calls) > 1:
            break
        time.sleep(.1)
        remote.rpc({'operation': 'snapshot', 'sessions': ['child']})
    assert len(calls) == 2


def _helper_lease(target):
    return target.on_workers(store.typing_held, 'child')


@pytest.mark.asyncio
async def test_typing_lease_is_mirrored_and_defers_the_helpers_nudge(pods, instant, monkeypatch):
    rt, target = pods
    calls, done = _typed(monkeypatch)
    _agent(target, 'claude')
    _urgent_message(target, 'review')
    store.ensure_uid('child', create=True)
    store.take_typing('child', 'tab-a')
    await rt._poll_remote('child', target)
    assert _helper_lease(target)['holder'] == 'tab-a'
    assert not done.wait(.5)
    store.release_typing('child', 'tab-a')
    await rt._poll_remote('child', target)
    assert _helper_lease(target) is None
    assert done.wait(5)
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_typing_lease_is_not_sent_to_a_helper_without_the_feature(pods):
    rt, target = pods
    target.features = frozenset(f for f in release.FEATURES if f != 'typing')
    store.ensure_uid('child', create=True)
    store.take_typing('child', 'tab-a')
    await rt._poll_remote('child', target)
    snapshot = [r for r in target.requests if r['operation'] == 'snapshot'][0]
    assert 'typing' not in snapshot
    assert _helper_lease(target) is None


def test_set_typing_sets_replaces_and_clears(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path))
    store.set_typing('s', {'holder': 'a', 'ttl': 20})
    assert store.typing_held('s')['holder'] == 'a'
    store.set_typing('s', {'holder': 'b', 'ttl': 20})
    assert store.typing_held('s')['holder'] == 'b'
    store.set_typing('s', {'holder': '', 'ttl': 20})
    assert store.typing_held('s') is None
    store.set_typing('s', {'holder': 'a', 'ttl': 20})
    store.set_typing('s', None)
    assert store.typing_held('s') is None
    store.set_typing('s', {'holder': 'a', 'ttl': -1})
    assert store.typing_held('s') is None


def test_type_line_failures_do_not_raise(monkeypatch):
    def boom(*args, **kwargs):
        raise FileNotFoundError('zellij')
    monkeypatch.setattr(pane_input.subprocess, 'run', boom)
    monkeypatch.setattr(pane_input.subprocess, 'Popen', boom)
    assert pane_input.type_line('child', '3', 'hi') is False


class ZellijOnWorkers:
    """Stands in for the workers' zellij: names live in a set, creating an existing one is a bug."""

    def __init__(self, monkeypatch, live=()):
        self.live, self.created = set(live), []
        monkeypatch.setattr(remote.child_session, 'live_sessions', lambda env=None: sorted(self.live))
        monkeypatch.setattr(remote.child_session, '_create_detached', self._create)
        monkeypatch.setattr(remote.child_session.subprocess, 'run', lambda *a, **k: None)

    def _create(self, name, cwd, layout_file, env):
        assert name not in self.live
        self.live.add(name)
        self.created.append((name, Path(layout_file).read_text()))


def _resume(target, name, sid):
    target.on_workers(store.update_meta, name, {})
    folder = Path(target.workers_dir) / 'sessions' / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'resume.json').write_text(json.dumps(
        {'agent': 'claude', 'session_id': sid, 'cwd': '/', 'model': '', 'permission_mode': ''}))


@pytest.mark.asyncio
async def test_workers_restart_starts_every_agent_without_a_viewer(pods, monkeypatch):
    rt, target = pods
    zellij = ZellijOnWorkers(monkeypatch, live=['kept'])
    ids = {'child': '11111111-1111-1111-1111-111111111111', 'kept': '22222222-2222-2222-2222-222222222222',
           'fresh': None}
    for name, sid in ids.items():
        if sid:
            _resume(target, name, sid)
        await rt._ensure_remote_session(name, target, '/')
    assert [n for n, _ in zellij.created] == ['child', 'fresh']
    layouts = dict(zellij.created)
    assert 'claude --resume ' + ids['child'] in layouts['child']
    assert 'kept' not in layouts  # a live zellij is not duplicated
    assert 'ensure-session' in target.operations


@pytest.mark.asyncio
async def test_older_helper_without_ensure_session_falls_back_to_viewer_attach(pods, monkeypatch):
    rt, target = pods

    async def old_call(request, timeout=15):
        raise ValueError('Unknown remote operation')
    target.call = old_call
    await rt._ensure_remote_session('child', target, '/')  # no raise


def _pi_resume(target, name, sid):
    target.on_workers(store.update_meta, name, {})
    folder = Path(target.workers_dir) / 'sessions' / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'resume.json').write_text(json.dumps(
        {'agent': 'pi', 'session_id': sid, 'cwd': '/', 'model': 'openrouter/deepseek/deepseek-v4.1-flash-1214'}))


def _fake_ttyd(tmp_path, monkeypatch):
    ttyd = tmp_path / 'ttyd'
    ttyd.write_text('#!/usr/bin/env python3\nimport http.server as h, sys\n'
                    'class Ok(h.BaseHTTPRequestHandler):\n    def do_GET(s): s.send_response(200); s.end_headers()\n'
                    'h.HTTPServer(("127.0.0.1", int(sys.argv[sys.argv.index("-p") + 1])), Ok).serve_forever()\n')
    ttyd.chmod(0o755)
    monkeypatch.setenv('DEVBOX_TTYD', str(ttyd))


@pytest.mark.asyncio
async def test_workers_restart_restores_a_pi_session_with_its_extension_and_conversation(pods, monkeypatch, tmp_path):
    rt, target = pods
    zellij = ZellijOnWorkers(monkeypatch)
    sid = '5f6cc8a9-4b8e-4a7d-9d39-6b9a0d5a1c82'
    _pi_resume(target, 'child', sid)
    _fake_ttyd(tmp_path, monkeypatch)
    rt.targets['remote'] = {'type': 'remote'}
    rt.sessions['child'].update(environment='remote', connection='stopped')
    rt.remotes.pop('child')
    rt.to_restore = ['child']
    monkeypatch.setattr(runtime.environments, 'resolve', lambda config: _done({'type': 'remote'}))
    monkeypatch.setattr(runtime, 'Remote', lambda config: _Connectable(target))
    await rt.restore()
    await rt._restore_tasks['child']
    try:
        assert rt.sessions['child']['connection'] == 'connected'
        assert [n for n, _ in zellij.created] == ['child']
        layout = zellij.created[0][1]
        assert 'pi --extension' in layout and '--session ' + sid in layout
        assert '--model openrouter/deepseek/deepseek-v4.1-flash-1214' in layout
    finally:
        await rt.disconnect('child')


@pytest.mark.asyncio
async def test_reconnect_of_a_pi_session_recreates_its_zellij_without_a_viewer(pods, monkeypatch, tmp_path):
    """A concurrent ensure/reconnect while restore is waiting must not mark the session connected and
    skip its zellij. Pi has no recorded devbox provider, so the old reconnect path skipped ensure-session."""
    rt, target = pods
    zellij = ZellijOnWorkers(monkeypatch)
    sid = '5f6cc8a9-4b8e-4a7d-9d39-6b9a0d5a1c82'
    _pi_resume(target, 'child', sid)
    _fake_ttyd(tmp_path, monkeypatch)
    rt.targets['remote'] = {'type': 'remote'}
    rt.sessions['child']['connection'] = 'disconnected'
    rt.remotes.pop('child')
    monkeypatch.setattr(runtime.environments, 'resolve', lambda config: _done({'type': 'remote'}))
    monkeypatch.setattr(runtime, 'Remote', lambda config: _Connectable(target))
    entry = await rt.ensure('child', 'remote', '/')
    try:
        assert entry['connection'] == 'connected'
        assert [n for n, _ in zellij.created] == ['child']
        layout = zellij.created[0][1]
        assert 'pi --extension' in layout and '--session ' + sid in layout
    finally:
        await rt.disconnect('child')


@pytest.mark.asyncio
async def test_ensure_with_restoring_recreates_the_zellij_before_the_terminal(pods, monkeypatch, tmp_path):
    rt, target = pods
    zellij = ZellijOnWorkers(monkeypatch)
    ttyd = tmp_path / 'ttyd'
    ttyd.write_text('#!/usr/bin/env python3\nimport http.server as h, sys\n'
                    'class Ok(h.BaseHTTPRequestHandler):\n    def do_GET(s): s.send_response(200); s.end_headers()\n'
                    'h.HTTPServer(("127.0.0.1", int(sys.argv[sys.argv.index("-p") + 1])), Ok).serve_forever()\n')
    ttyd.chmod(0o755)
    monkeypatch.setenv('DEVBOX_TTYD', str(ttyd))
    rt.targets['remote'] = {'type': 'remote'}
    rt.sessions.pop('child')
    rt.remotes.pop('child')
    monkeypatch.setattr(runtime.environments, 'resolve', lambda config: _done({'type': 'remote'}))
    monkeypatch.setattr(runtime, 'Remote', lambda config: _Connectable(target))
    entry = await rt.ensure('child', 'remote', '/', restoring=True)
    try:
        assert entry['connection'] == 'connected'
        assert [n for n, _ in zellij.created] == ['child']
    finally:
        await rt.disconnect('child')


async def _done(value):
    return value


class _Connectable:
    def __init__(self, target):
        self.target = target
        self.features = target.features

    async def connect(self):
        pass

    async def call(self, request, timeout=15):
        return await self.target.call(request, timeout)

    async def close(self):
        pass


def test_relayed_call_waits_out_a_gateway_restart(pods, monkeypatch, capsys):
    """A spawn queued while the gateway is down is answered once it is back, however long that takes."""
    rt, target = pods
    monkeypatch.setattr(remote, 'NOTICE_AFTER', 0)
    monkeypatch.setenv('DEVBOX_RELAY_WAIT', '100')
    monkeypatch.setenv('DEVBOX_SESSION', 'child')
    queue = Path(os.environ['DEVBOX_STATE_DIR']) / 'requests'
    result = {}

    def call():
        result['answer'] = remote.queue_request('spawn', {'name': 'x'})
    caller = threading.Thread(target=call)
    caller.start()
    deadline = time.time() + 5
    while not list(queue.glob('*.json')) and time.time() < deadline:
        time.sleep(.05)
    request = next(queue.glob('*.json'))
    old = time.time() - 60  # older than the previous 30s cutoff, as after a 30s restart
    os.utime(request, (old, old))
    time.sleep(.5)  # the gateway is still down: nothing answers
    assert remote.snapshot([], {})['requests'] == [json.loads(request.read_text())]
    ident = json.loads(request.read_text())['id']
    remote.snapshot([], {ident: {'name': 'x'}})  # the gateway is back and answers
    caller.join(10)
    assert result['answer'] == {'name': 'x'}
    assert 'waiting for devbox gateway' in capsys.readouterr().err


def test_relay_wait_is_configurable(monkeypatch):
    assert remote.relay_wait() == 120
    monkeypatch.setenv('DEVBOX_RELAY_WAIT', '300')
    assert remote.relay_wait() == 300
    monkeypatch.setenv('DEVBOX_RELAY_WAIT', 'soon')
    assert remote.relay_wait() == 120


def test_helper_sessions_name_the_helper_as_their_install(monkeypatch):
    """The shared agent entry and the native CLI shims send these sessions to this helper."""
    env = remote.owner_env()
    assert env['DEVBOX_APP_DIR'] == str(remote.ROOT) and env['DEVBOX_PYTHON'] == sys.executable
    assert env['DEVBOX_BIN_DIR'] == str(remote.ROOT / 'bin')
    monkeypatch.setattr(sys, 'argv', ['remote.py', 'nothing'])
    for key in env:
        monkeypatch.setenv(key, 'a native install')  # recorded, so the test leaves os.environ as it was
    with pytest.raises(ValueError):
        remote.main()
    assert {key: os.environ[key] for key in env} == env


# --- hook state mirrored to the helper ---

def _state_on_gateway():
    from devbox.widgets import widgets
    by = widgets.actor('child', None, 'uid-child')
    widgets.set_items('child', 'status', [{'id': widgets.STATUS_ID, 'goal': 'Ship it', 'state': 'testing', 'next': 'merge'}], by, None)
    widgets.patch('child', 'needs', [{'op': 'add', 'fields': {'text': 'Approve the plan', 'kind': 'decide'}}], by)


@pytest.mark.asyncio
async def test_hook_state_is_mirrored_and_injected_on_the_helper(pods):
    from devbox.messaging import hook_context
    rt, target = pods
    _state_on_gateway()
    await rt.sync_hook_state('child', target)
    text = target.on_workers(hook_context.session_start, 'child')
    assert 'Goal: Ship it' in text and 'Approve the plan' in text
    await rt.sync_hook_state('child', target)  # unchanged: not sent again
    assert target.operations == ['hook-state']


@pytest.mark.asyncio
async def test_hook_settings_reach_the_helper_and_a_closed_item_is_noticed_once(pods, monkeypatch, tmp_path):
    from devbox.messaging import hook_context
    from devbox.widgets import widgets
    rt, target = pods
    _state_on_gateway()
    await rt.sync_hook_state('child', target)
    target.on_workers(hook_context.start_cursor, 'child', 1)
    item = widgets.read('child', 'needs')['items'][0]
    widgets.patch('child', 'needs', [{'op': 'update', 'id': item['id'], 'fields': {'state': 'done'}}],
                  widgets.actor('user', None, 'uid-user'))
    await rt.sync_hook_state('child', target)
    assert 'done' in target.on_workers(hook_context.needs_notice, 'child')
    assert target.on_workers(hook_context.needs_notice, 'child') is None
    (tmp_path / 'config.toml').write_text('[hooks]\nsession_state = false\n')
    rt_text = hook_context.mirror_for('child')['settings']
    assert rt_text['session_state'] is False
    await rt.sync_hook_state('child', target)
    assert target.on_workers(hook_context.session_start, 'child') is None


@pytest.mark.asyncio
async def test_hook_state_is_not_sent_to_a_helper_without_the_feature(pods):
    rt, target = pods
    target.features = frozenset(f for f in release.FEATURES if f != 'hook-state')
    _state_on_gateway()
    await rt.sync_hook_state('child', target)
    assert target.operations == []


@pytest.mark.asyncio
async def test_a_failed_mirror_write_does_not_raise_and_retries(pods, monkeypatch):
    rt, target = pods
    _state_on_gateway()

    async def broken(request, timeout=15):
        raise RuntimeError('read-only')
    good = target.call
    target.call = broken
    await rt.sync_hook_state('child', target)  # swallowed
    target.call = good
    await rt.sync_hook_state('child', target)
    assert target.operations == ['hook-state']


@pytest.mark.asyncio
async def test_a_recreated_session_starts_with_fresh_hook_cursors(pods):
    from devbox.messaging import hook_context
    rt, target = pods
    store.update_meta('child', {'uid': 'one'})
    await rt.sync_hook_state('child', target)
    target.on_workers(hook_context.start_cursor, 'child', 5)
    store.update_meta('child', {'uid': 'two'})
    await rt.sync_hook_state('child', target)
    assert target.on_workers(hook_context._read_state, 'child') == {'uid': 'two'}


@pytest.mark.asyncio
async def test_many_agent_closes_do_not_hide_a_user_close(pods):
    from devbox.messaging import hook_context
    from devbox.widgets import widgets
    rt, target = pods
    by_agent = widgets.actor('child', None, 'uid-child')
    for n in range(25):
        widgets.patch('child', 'needs', [{'op': 'add', 'fields': {'text': 'item %d' % n}}], by_agent)
    items = widgets.read('child', 'needs')['items']
    await rt.sync_hook_state('child', target)
    target.on_workers(hook_context.start_cursor, 'child', 1)
    widgets.patch('child', 'needs', [{'op': 'update', 'id': items[0]['id'], 'fields': {'state': 'done'}}], widgets.actor('user', None, 'uid-user'))
    for i in items[1:]:
        widgets.patch('child', 'needs', [{'op': 'update', 'id': i['id'], 'fields': {'state': 'done'}}], by_agent)
    await rt.sync_hook_state('child', target)
    assert items[0]['id'] + ' done' in target.on_workers(hook_context.needs_notice, 'child')


@pytest.mark.asyncio
async def test_first_mirror_has_the_stable_uid_so_cursors_survive(pods):
    from devbox.messaging import hook_context
    rt, target = pods
    await rt.sync_hook_state('child', target)
    target.on_workers(hook_context.start_cursor, 'child', 5)
    store.ensure_uid('child', create=True)  # a later widget command: the same uid
    await rt.sync_hook_state('child', target)
    assert target.on_workers(hook_context._read_state, 'child')['needs_seen'] == 5


@pytest.mark.asyncio
async def test_helper_clock_skew_does_not_hide_a_user_tick(pods, monkeypatch):
    from devbox.messaging import hook_context
    from devbox.widgets import widgets
    rt, target = pods
    clock = {'now': 995.0}
    real = target.on_workers

    def on_helper(fn, *args):  # the helper's clock is 5 s ahead of the gateway's
        monkeypatch.setattr(time, 'time', lambda: clock['now'] + 5)
        try:
            return real(fn, *args)
        finally:
            monkeypatch.setattr(time, 'time', lambda: clock['now'])
    monkeypatch.setattr(target, 'on_workers', on_helper)
    monkeypatch.setattr(time, 'time', lambda: clock['now'])
    _state_on_gateway()
    await rt.sync_hook_state('child', target)
    on_helper(hook_context.start_cursor, 'child')  # SessionStart, at gateway time 995
    item = widgets.read('child', 'needs')['items'][0]
    clock['now'] = 996.0
    widgets.patch('child', 'needs', [{'op': 'update', 'id': item['id'], 'fields': {'state': 'done'}}], widgets.actor('user', None, 'uid-user'))
    await rt.sync_hook_state('child', target)
    assert item['id'] + ' done' in (on_helper(hook_context.needs_notice, 'child') or '')


@pytest.mark.asyncio
async def test_a_killed_session_is_not_recreated_by_the_mirror(pods):
    rt, target = pods
    del rt.sessions['child'], rt.remotes['child']  # killed: its relay is gone
    await rt.sync_hook_state('child', target)
    assert target.operations == []


@pytest.mark.asyncio
async def test_mirror_is_sent_before_the_session_is_registered_and_dropped_on_kill(pods, monkeypatch):
    from devbox.messaging import hook_context
    rt, target = pods
    del rt.sessions['child']  # a new session: its remote is set, its entry not yet
    _state_on_gateway()
    await rt.sync_hook_state('child', target)
    assert 'Goal: Ship it' in target.on_workers(hook_context.session_start, 'child')
    monkeypatch.setattr(remote.subprocess, 'run', lambda *a, **k: None)  # no zellij here
    target.on_workers(remote.rpc, {'operation': 'kill', 'session': 'child'})
    assert target.on_workers(hook_context._mirror, 'child') is None


def test_mirror_is_not_prepared_for_a_session_with_no_directory(pods):
    from devbox.messaging import hook_context
    assert hook_context.mirror_for('ghost') is None
    assert not os.path.exists(store.session_dir('ghost'))


def test_cursors_taken_before_the_first_mirror_move_to_the_gateway_clock(pods, monkeypatch):
    from devbox.messaging import hook_context
    rt, target = pods
    monkeypatch.setattr(hook_context.time, 'time', lambda: 1000.0)  # the helper's clock
    target.on_workers(functools.partial(store.ensure_uid, 'child', create=True))
    target.on_workers(hook_context.start_cursor, 'child')
    target.on_workers(hook_context.write_mirror, 'child', {'uid': 'u', 'now': 995.0, 'settings': {}, 'status': {}, 'needs': []})
    assert target.on_workers(hook_context._read_state, 'child')['needs_seen'] == 995.0


@pytest.mark.asyncio
async def test_the_uid_lock_is_taken_once_per_connection_not_every_poll(pods, monkeypatch):
    rt, target = pods
    calls = []
    real = store.ensure_uid
    monkeypatch.setattr(store, 'ensure_uid', lambda *a, **k: calls.append(a) or real(*a, **k))
    for _ in range(3):
        await rt.sync_hook_state('child', target)
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_a_slow_mirror_does_not_hold_up_the_poll(pods, monkeypatch):
    rt, target = pods
    release = asyncio.Event()

    async def slow(name, remote):
        await release.wait()
    monkeypatch.setattr(rt, 'sync_hook_state', slow)
    target.call = _with_snapshot(target)
    await asyncio.wait_for(rt._poll_remote('child', target), 2)  # returns while the mirror is still running
    task = rt._hook_tasks['child']
    assert not task.done()
    rt.start_hook_sync('child', target)  # one at a time
    assert rt._hook_tasks['child'] is task
    release.set()
    await task


@pytest.mark.asyncio
async def test_a_timed_out_mirror_read_is_not_stacked_by_later_polls(pods, monkeypatch):
    import threading
    from devbox.messaging import hook_context
    rt, target = pods
    release, started = threading.Event(), []
    real = hook_context.mirror_for

    def blocked(name):
        started.append(name)
        release.wait(5)
        return real(name)
    monkeypatch.setattr(hook_context, 'mirror_for', blocked)
    monkeypatch.setattr(rt, 'HOOK_PREP_TIMEOUT', 0.05)
    for _ in range(4):
        await rt.sync_hook_state('child', target)
    assert len(started) == 1
    release.set()
    await asyncio.wait_for(asyncio.shield(rt._hook_reads['child']), 2)
    await rt.sync_hook_state('child', target)
    assert len(started) == 2
