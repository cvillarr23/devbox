"""Ending a remote session moves its folder on the target to the target's archive, bound to the session's uid.

The fake target runs the real helper (remote.rpc) against a state directory of its own."""
import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.install import release
from devbox.messaging import messages
from devbox.remote import remote
from devbox.runtime import runtime, target_archive
from devbox.store import devbox_store as store
from devbox.store import history

FAR = {'type': 'ssh', 'host': 'far.example.com'}


class Target:
    """A host whose helper keeps its state in STATE. Operations in `failing` raise; those in `hanging` never answer."""

    def __init__(self, state):
        self.state = state
        self.features = frozenset(release.FEATURES)
        self.requests, self.failing, self.hanging = [], set(), set()
        self.reachable, self.opened, self.closed = True, 0, 0
        self.zellij = subprocess.CompletedProcess([], 1, '', 'No active zellij sessions found.')

    def run(self, argv, **kwargs):
        """subprocess.run on the host: `zellij list-sessions` answers self.zellij, the rest does nothing."""
        return self.zellij if argv[:2] == ['zellij', 'list-sessions'] else subprocess.CompletedProcess(argv, 0, '', '')

    def runs(self, *names):
        self.zellij = subprocess.CompletedProcess([], 0, ''.join('%s [Created 1h ago]\n' % n for n in names), '')

    def on(self, fn, *args, **kwargs):
        gateway = os.environ['DEVBOX_STATE_DIR']
        os.environ['DEVBOX_STATE_DIR'] = str(self.state)
        try:
            return fn(*args, **kwargs)
        finally:
            os.environ['DEVBOX_STATE_DIR'] = gateway

    def operations(self):
        return [r['operation'] for r in self.requests]

    def folder(self, name='kid'):
        return Path(self.state) / 'sessions' / name

    def archived(self, name='kid'):
        return sorted((Path(self.state) / 'sessions/.archive').glob(name + '-*'))


class Connection:
    """One runtime.Remote to TARGET."""

    def __init__(self, target):
        self.target, self.features = target, frozenset()

    async def connect(self):
        if not self.target.reachable:
            raise OSError('no route to host')
        self.features = self.target.features
        self.target.opened += 1

    async def call(self, request, timeout=15):
        self.target.requests.append(request)
        if request['operation'] in self.target.hanging:
            await asyncio.Event().wait()
        if request['operation'] in self.target.failing:
            raise RuntimeError('Target did not answer')
        return self.target.on(remote.rpc, request)

    async def close(self):
        self.target.closed += 1


class _Writer:
    def close(self):
        pass

    async def wait_closed(self):
        pass


class _Terminal:
    returncode = None

    def terminate(self):
        self.returncode = 0

    async def wait(self):
        return 0


@pytest.fixture
def target(tmp_path):
    (tmp_path / 'far').mkdir()
    return Target(tmp_path / 'far')


@pytest.fixture
def rt(tmp_path, monkeypatch, target):
    """A gateway with the real ensure() and kill(), whose environment `far` is the fake target."""
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'gateway'))
    monkeypatch.setenv('DEVBOX_CONFIG', str(tmp_path / 'config.toml'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))

    async def resolve(config):
        return dict(config)

    async def process(*command, **kwargs):
        return _Terminal()

    async def open_connection(host, port):
        return None, _Writer()
    monkeypatch.setattr(runtime.environments, 'resolve', resolve)
    monkeypatch.setattr(runtime, 'Remote', lambda config: Connection(target))
    monkeypatch.setattr(runtime.asyncio, 'create_subprocess_exec', process)
    monkeypatch.setattr(runtime.asyncio, 'open_connection', open_connection)
    monkeypatch.setattr(remote.subprocess, 'run', target.run)
    return new_gateway()


def new_gateway():
    instance = runtime.Runtime()
    instance.targets['far'] = dict(FAR)
    instance.targets['other'] = {'type': 'ssh', 'host': 'other.example.com'}
    return instance


async def settle(rt):
    while rt._deferred:
        await asyncio.gather(*list(rt._deferred), return_exceptions=True)


def mail(target, name='kid'):
    target.on(messages.deliver, name, {'session': 'pm', 'pane': None}, None, 'question', 'old news')


def pending():
    return [e['name'] for e in target_archive.due(FAR, runtime._same_target)]


@pytest.mark.asyncio
async def test_a_kill_archives_the_folder_on_the_target_with_its_inbox(rt, target):
    await rt.ensure('kid', 'far', '/')
    mail(target)
    await rt.kill('kid')
    await settle(rt)
    assert not target.folder().exists()
    [folder] = target.archived()
    assert list((folder / 'inbox').iterdir()) and pending() == []
    assert target.opened == target.closed


@pytest.mark.asyncio
async def test_a_kill_right_after_the_connect_archives_too(rt, target):
    """The first meta the target gets already carries the uid the archive is bound to, even with no hook mirror."""
    target.features -= {'hook-state'}
    await rt.ensure('kid', 'far', '/')
    await rt.kill('kid')
    await settle(rt)
    assert not target.folder().exists() and len(target.archived()) == 1


@pytest.mark.parametrize('meta', [{'uid': 'someone-else'}, {'uid': ''}, None])
def test_the_helper_leaves_a_folder_that_is_not_the_sessions(rt, target, meta):
    if meta is not None:
        target.on(store.replace_meta, 'kid', meta)
    for uid in ('mine', ''):
        target.on(remote.rpc, {'operation': 'archive', 'sessions': [{'session': 'kid', 'uid': uid}]})
    assert target.folder().exists() == (meta is not None)
    assert target.archived() == []


def test_one_failing_folder_does_not_stop_the_others(rt, target):
    for name in ('bad', 'kid'):
        target.on(store.replace_meta, name, {'uid': 'uid-' + name})
    (target.folder('bad') / 'meta.json').write_text('{')
    answer = target.on(remote.rpc, {'operation': 'archive', 'sessions': [
        {'session': '../bad', 'uid': 'uid-path'}, {'session': 'bad', 'uid': 'uid-bad'}, {'session': 'kid', 'uid': 'uid-kid'}]})
    assert answer == {'failed': ['uid-path', 'uid-bad']}
    assert target.folder('bad').exists() and len(target.archived()) == 1


@pytest.mark.asyncio
async def test_a_folder_the_helper_could_not_move_stays_pending(rt, target):
    await rt.ensure('kid', 'far', '/')
    (target.folder() / 'meta.json').write_text('{')
    await rt.kill('kid')
    await settle(rt)
    assert pending() == ['kid']


@pytest.mark.asyncio
@pytest.mark.parametrize('operations', [{'archive'}, {'kill', 'archive'}])
async def test_a_failing_target_leaves_the_kill_complete_and_the_folder_pending(rt, target, operations):
    await rt.ensure('kid', 'far', '/')
    target.failing = operations
    await rt.kill('kid')
    await settle(rt)
    assert 'kid' not in rt.sessions and not os.path.exists(store.session_dir('kid'))
    assert target.folder().exists() and pending() == ['kid']
    assert target.opened == target.closed


@pytest.mark.asyncio
async def test_a_kill_does_not_wait_for_a_hanging_archive(rt, target):
    await rt.ensure('kid', 'far', '/')
    target.hanging = {'archive'}
    await asyncio.wait_for(rt.kill('kid'), 5)
    assert 'kid' not in rt.sessions and not rt.killing and not os.path.exists(store.session_dir('kid'))
    await asyncio.sleep(0)
    for task in list(rt._deferred):
        task.cancel()
    await settle(rt)
    assert pending() == ['kid'] and target.opened == target.closed


@pytest.mark.asyncio
async def test_the_connection_is_closed_when_the_local_cleanup_fails(rt, target, monkeypatch):
    await rt.ensure('kid', 'far', '/')
    monkeypatch.setattr(rt, '_rehome_children', lambda *args: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        await rt.kill('kid')
    await settle(rt)
    assert target.opened == target.closed and target.folder().exists()


@pytest.mark.asyncio
async def test_a_disconnected_session_is_archived_over_one_fresh_connection(rt, target):
    await rt.ensure('kid', 'far', '/')
    await rt.disconnect('kid')
    await rt.kill('kid')
    await settle(rt)
    assert not target.folder().exists() and len(target.archived()) == 1
    assert target.opened == target.closed == 2


@pytest.mark.asyncio
async def test_cancelling_a_kill_closes_the_connection_it_opened(rt, target):
    await rt.ensure('kid', 'far', '/')
    await rt.disconnect('kid')
    target.hanging = {'kill'}
    kill = asyncio.create_task(rt.kill('kid'))
    while target.operations()[-1] != 'kill':
        await asyncio.sleep(0)
    kill.cancel()
    with pytest.raises(asyncio.CancelledError):
        await kill
    assert 'kid' in rt.sessions and target.opened == target.closed


@pytest.mark.asyncio
async def test_an_unreachable_target_is_cleaned_at_the_next_connect_after_a_restart(rt, target):
    await rt.ensure('kid', 'far', '/')
    await rt.disconnect('kid')
    target.reachable = False
    await rt.kill('kid')
    await settle(rt)
    assert target.folder().exists() and pending() == ['kid']
    target.reachable = True
    rt = new_gateway()
    await rt.ensure('elsewhere', 'other', '/')  # another host gets nothing
    assert target.folder().exists() and pending() == ['kid']
    await rt.ensure('next', 'far', '/')
    await settle(rt)
    assert not target.folder().exists() and len(target.archived()) == 1 and pending() == []
    assert target.folder('next').exists()


@pytest.mark.asyncio
async def test_a_reused_name_starts_without_the_old_sessions_files(rt, target):
    await rt.ensure('kid', 'far', '/')
    mail(target)
    target.failing = {'archive'}
    await rt.kill('kid')
    await settle(rt)
    target.failing, target.requests = set(), []
    await rt.ensure('kid', 'far', '/')
    assert target.operations().index('archive') < target.operations().index('meta')
    assert target.on(messages.unread_count, 'kid') == 0 and len(target.archived()) == 1
    assert target.on(store.read_meta, 'kid')['uid'] == store.read_meta('kid')['uid'] != ''


@pytest.mark.asyncio
@pytest.mark.parametrize('broken', ['failing', 'hanging', 'old helper'])
async def test_a_new_session_starts_in_the_old_folder_when_it_cannot_be_archived(rt, target, monkeypatch, broken):
    """The rare case: the new session inherits the files, its uid takes the folder over, and nothing stays pending."""
    monkeypatch.setattr(rt, 'REUSE_TIMEOUT', .05)
    await rt.ensure('kid', 'far', '/')
    mail(target)
    target.failing = {'archive'}
    await rt.kill('kid')
    await settle(rt)
    target.failing = {'archive'} if broken == 'failing' else set()
    target.hanging = {'archive'} if broken == 'hanging' else set()
    if broken == 'old helper':
        target.features -= {'archive'}
    entry = await asyncio.wait_for(rt.ensure('kid', 'far', '/'), 5)
    assert entry['connection'] == 'connected' and pending() == []
    assert target.on(store.read_meta, 'kid')['uid'] == store.read_meta('kid')['uid']
    assert target.on(messages.unread_count, 'kid') == 1
    assert target.opened == target.closed + 1  # the session's own connection was not the one that failed
    target.failing, target.hanging = set(), set()
    await rt.remotes['kid'].call({'operation': 'snapshot', 'sessions': ['kid']})


@pytest.mark.asyncio
@pytest.mark.parametrize('broken', [False, True])
async def test_sessions_reconnecting_together_send_the_pending_list_once(rt, target, broken):
    for name in ('a', 'b'):
        target.on(store.replace_meta, name, {'uid': 'uid-' + name})
        target_archive.add(name, 'uid-' + name, FAR)
    target.failing = {'archive'} if broken else set()
    for name in ('one', 'two', 'three'):
        await rt.ensure(name, 'far', '/')
    await settle(rt)
    await rt.ensure('four', 'far', '/')
    await settle(rt)
    assert target.operations().count('archive') == 1
    assert pending() == (['a', 'b'] if broken else [])


@pytest.mark.asyncio
async def test_a_start_does_not_wait_for_the_other_pending_folders(rt, target):
    target_archive.add('gone', 'uid-gone', FAR)
    target.hanging = {'archive'}
    entry = await asyncio.wait_for(rt.ensure('kid', 'far', '/'), 5)
    assert entry['connection'] == 'connected' and pending() == ['gone']
    for task in list(rt._deferred):
        task.cancel()


@pytest.mark.asyncio
@pytest.mark.parametrize('answer', ['still running', 'zellij broken'])
async def test_a_folder_whose_zellij_may_still_run_stays_until_it_is_gone(rt, target, answer):
    await rt.ensure('kid', 'far', '/')
    if answer == 'still running':
        target.runs('other', 'kid')
    else:
        target.zellij = subprocess.CompletedProcess([], 101, '', 'panicked')
    await rt.kill('kid')
    await settle(rt)
    assert 'kid' not in rt.sessions and target.folder().exists() and pending() == ['kid']
    target.runs('other')
    await rt.ensure('next', 'far', '/')
    await settle(rt)
    assert not target.folder().exists() and pending() == []


def test_an_exited_zellij_session_counts_as_gone(rt, target):
    target.on(store.replace_meta, 'kid', {'uid': 'u'})
    target.zellij = subprocess.CompletedProcess([], 0, 'kid [Created 1h ago] (EXITED - attach to resurrect)\n', '')
    assert target.on(remote.rpc, {'operation': 'archive', 'sessions': [{'session': 'kid', 'uid': 'u'}]}) == {'failed': []}
    assert not target.folder().exists()


@pytest.mark.asyncio
async def test_an_older_helper_is_not_asked_and_the_folder_waits_for_its_update(rt, target):
    target.features -= {'archive'}
    await rt.ensure('kid', 'far', '/')
    await rt.kill('kid')
    await settle(rt)
    assert 'archive' not in target.operations() and pending() == ['kid']
    assert target.opened == target.closed


@pytest.mark.asyncio
async def test_a_session_whose_zellij_may_not_be_ours_leaves_the_folder(rt, target):
    await rt.ensure('kid', 'far', '/')
    await rt.kill('kid', end_zellij=False)
    await settle(rt)
    assert target.folder().exists() and pending() == [] and 'kill' not in target.operations()
    assert target.opened == target.closed


@pytest.mark.asyncio
async def test_a_target_on_the_gateways_own_state_keeps_one_archive_and_its_history(rt, target):
    target.state = os.environ['DEVBOX_STATE_DIR']
    await rt.ensure('kid', 'far', '/')
    await rt.kill('kid')
    await settle(rt)
    [entry] = history.entries()
    assert [p.name for p in target.archived()] == [entry['archive']] and pending() == []


@pytest.mark.parametrize('text', ['{', '{}', '[1, {"name": "kid"}]'])
def test_an_unreadable_list_counts_as_empty(rt, text):
    Path(target_archive.path()).write_text(text)
    assert pending() == []
    target_archive.add('kid', 'u', FAR)
    assert pending() == ['kid']


def test_the_list_keeps_the_newest(rt, monkeypatch):
    monkeypatch.setattr(target_archive, 'MAX_PENDING', 2)
    for name in ('a', 'b', 'c'):
        target_archive.add(name, 'uid-' + name, FAR)
    assert pending() == ['b', 'c']
    assert len(json.loads(Path(target_archive.path()).read_text())) == 2
