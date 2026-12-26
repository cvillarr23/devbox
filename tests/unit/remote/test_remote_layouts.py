"""Pane layouts on a remote target: the gateway sends the helper each session's layout, and the helper
creates, resumes and restores the session with it. The fake target runs the real helper (remote.rpc) against a
second state directory."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_remote_state import pods  # noqa: F401,E402  (pods is a fixture)
from devbox.install import release  # noqa: E402
from devbox.runtime import runtime, spawn  # noqa: E402
from devbox.store import devbox_store as store  # noqa: E402
from devbox.store import settings_registry  # noqa: E402

SID = '0b7f3c52-8a1e-4d2b-9c61-5e4f7a8b9c10'


class _Terminal:
    returncode = None


class _Writer:
    def close(self):
        pass

    async def wait_closed(self):
        pass


@pytest.fixture
def far(pods, tmp_path, monkeypatch):
    """A gateway with the real ensure() whose environment far is the fake target; rt.zellij lists what the
    target created, as (name, layout text)."""
    rt, target = pods
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    monkeypatch.setenv('DEVBOX_WORKSPACE', str(tmp_path))
    rt.targets['far'] = {'type': 'ssh', 'host': 'far.example.com'}

    async def nothing():
        pass
    target.connect = target.close = nothing

    async def resolve(config):
        return dict(config)

    async def process(*command, **kwargs):
        return _Terminal()

    async def connect(host, port):
        return None, _Writer()
    monkeypatch.setattr(runtime.environments, 'resolve', resolve)
    monkeypatch.setattr(runtime, 'Remote', lambda config: target)
    monkeypatch.setattr(runtime.asyncio, 'create_subprocess_exec', process)
    monkeypatch.setattr(runtime.asyncio, 'open_connection', connect)
    rt.zellij = []
    monkeypatch.setattr(spawn, 'live_sessions', lambda env=None: [])
    monkeypatch.setattr(spawn.subprocess, 'run', lambda argv, **k: subprocess.CompletedProcess(argv, 0, '', ''))
    monkeypatch.setattr(spawn, 'watch_trust', lambda name, cwd: None)
    monkeypatch.setattr(spawn, '_create_detached',
                        lambda name, cwd, layout_file, env: rt.zellij.append((name, Path(layout_file).read_text())))
    return rt, target


async def spawn_far(rt, parent, **args):
    result = await rt.spawn(parent, {'prompt': 'go', 'environment': 'far', **args})
    name, text = rt.zellij[-1]
    assert name == result['name']
    return name, text


def resumable(target, name):
    target.on_workers(lambda: (Path(store.session_dir(name)) / 'resume.json').write_text(json.dumps(
        {'agent': 'claude', 'session_id': SID, 'cwd': '/', 'updated_at': 1})))


async def restored(rt, target, name):
    """The layout the target recreates NAME with when the gateway restores it, as after a pod restart."""
    target.on_workers(lambda: (Path(store.session_dir(name)) / 'panes.json').unlink(missing_ok=True))
    await rt.ensure(name, 'far', '/', restoring=True)
    assert rt.zellij[-1][0] == name
    return rt.zellij[-1][1]


@pytest.mark.asyncio
@pytest.mark.parametrize('parent,args,three', [('pm', {}, False), ('pm', {'workflow': 'pm'}, True), (None, {}, True)],
                         ids=['child', 'pm', 'hand-spawned'])
async def test_a_remote_session_is_spawned_resumed_and_restored_with_its_layout(far, parent, args, three):
    rt, target = far
    await rt.ensure('pm', 'far', '/')
    name, text = await spawn_far(rt, parent, **args)
    assert ('htop' in text) is three
    rt.children.pop(name)  # the gateway restarted: no terminal is running
    assert ('htop' in await restored(rt, target, name)) is three
    resumable(target, name)
    rt.children.pop(name)
    again = await restored(rt, target, name)
    assert ('htop' in again) is three and 'claude --resume' in again


@pytest.mark.asyncio
async def test_a_hand_started_remote_session_is_created_by_attach_with_the_manual_layout(far):
    rt, target = far
    settings_registry.update({'sessions.layouts': {'manual': 'one'}})
    await rt.ensure('mine', 'far', '/')
    command = target.on_workers(spawn.terminal_command, 'mine', '/layout.kdl')
    assert 'htop' not in Path(command[-3]).read_text()


@pytest.mark.asyncio
async def test_an_older_helper_still_spawns_with_three_panes(far):
    rt, target = far
    target.features = frozenset(release.FEATURES) - {'pane-layout'}
    await rt.ensure('pm', 'far', '/')
    _, text = await spawn_far(rt, 'pm')
    assert 'htop' in text and 'panes' not in target.operations


def test_the_helper_refuses_a_bad_layout_or_session(pods):
    _, target = pods
    for request in ({'session': 'a', 'panes': {'side': 'x'}}, {'session': '../a', 'panes': {'side': []}}):
        with pytest.raises(ValueError):
            target.on_workers(runtime_rpc, {'operation': 'panes', **request})


def runtime_rpc(request):
    from devbox.remote import remote
    return remote.rpc(request)
