"""A remote (workers pod) session: the gateway's meta.json is mirrored to the helper's state,
and the helper nudges its idle agents. The fake target runs the real helper (remote.rpc)
against a second state directory."""
import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import devbox_store as store
import messages
import pane_input
import remote
import runtime


class FakeTarget:
    """Answers Runtime's remote calls with the helper, using the workers' state directory."""

    def __init__(self, gateway_dir, workers_dir):
        self.gateway_dir, self.workers_dir = gateway_dir, workers_dir
        self.operations = []

    def on_workers(self, fn, *args):
        os.environ['DEVBOX_STATE_DIR'] = str(self.workers_dir)
        try:
            return fn(*args)
        finally:
            os.environ['DEVBOX_STATE_DIR'] = str(self.gateway_dir)

    async def call(self, request):
        self.operations.append(request['operation'])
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
    assert calls == [('child', '3', '1 devbox message: run devbox-msg inbox --unread')]


def test_busy_agent_and_quiet_mail_are_not_nudged(pods, instant, monkeypatch):
    rt, target = pods
    calls, done = _typed(monkeypatch)
    _agent(target, 'claude', state='working')
    _urgent_message(target, 'review')
    _urgent_message(target, 'update', urgent=False)
    _snapshot(target)
    assert not done.wait(.5)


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


def test_type_line_failures_do_not_raise(monkeypatch):
    def boom(*args, **kwargs):
        raise FileNotFoundError('zellij')
    monkeypatch.setattr(pane_input.subprocess, 'run', boom)
    monkeypatch.setattr(pane_input.subprocess, 'Popen', boom)
    assert pane_input.type_line('child', '3', 'hi') is False
