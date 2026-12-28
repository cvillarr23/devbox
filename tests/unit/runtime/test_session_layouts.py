"""Which pane layout a session is created, resumed and restored with."""
import json
import subprocess
from pathlib import Path

import pytest

from devbox.runtime import runtime
from devbox.runtime import spawn
from devbox.runtime import succession
from devbox.agents import agent_state
from devbox.store import devbox_store as store
from devbox.store import pane_layouts
from devbox.store import settings_registry

SID = '0b7f3c52-8a1e-4d2b-9c61-5e4f7a8b9c10'
ONE = pane_layouts.BUILT_IN['one']
THREE = pane_layouts.BUILT_IN['three']


@pytest.fixture(autouse=True)
def home(state, monkeypatch):
    monkeypatch.delenv('DEVBOX_CONFIG', raising=False)
    monkeypatch.setenv('HOME', str(state))
    monkeypatch.setattr(Path, 'home', lambda: state)
    (state / '.config/devbox').mkdir(parents=True)
    return state


@pytest.fixture
def zellij(monkeypatch):
    """No zellij is running; lists (name, layout text) of every session created detached."""
    created = []
    monkeypatch.setattr(spawn, 'live_sessions', lambda env=None: [])
    monkeypatch.setattr(spawn.subprocess, 'run', lambda argv, **k: subprocess.CompletedProcess(argv, 0, '', ''))
    monkeypatch.setattr(spawn, 'watch_trust', lambda name, cwd: None)
    monkeypatch.setattr(spawn, '_create_detached',
                        lambda name, cwd, layout_file, env: created.append((name, Path(layout_file).read_text())))
    return created


class _Terminal:
    returncode = None


@pytest.fixture
def rt(state, monkeypatch, zellij):
    """A runtime with the real ensure(), whose terminal process and port are fakes."""
    rt = runtime.Runtime()

    async def process(*command, **kwargs):
        return _Terminal()

    class Writer:
        def close(self):
            pass

        async def wait_closed(self):
            pass

    async def connect(host, port):
        return None, Writer()
    monkeypatch.setattr(runtime.asyncio, 'create_subprocess_exec', process)
    monkeypatch.setattr(runtime.asyncio, 'open_connection', connect)
    monkeypatch.setattr(runtime.settings_registry, 'get', _settings_in(state))
    return rt


def _settings_in(state):
    real = settings_registry.get
    return lambda key, env=None: str(state) if key == 'general.workspace' else real(key, env)


def htop(layout_text):
    return 'htop' in layout_text


async def spawned(rt, zellij, parent, **args):
    result = await rt.spawn(parent, {'prompt': 'go', 'cwd': rt.sessions['pm']['cwd'] if parent else '', **args})
    name, text = zellij[-1]
    assert name == result['name']
    return name, text


def resumable(name, cwd):
    """Give NAME a conversation to resume."""
    (Path(store.session_dir(name)) / 'resume.json').write_text(json.dumps(
        {'agent': 'claude', 'session_id': SID, 'cwd': str(cwd), 'updated_at': 1}))


def restored(rt, zellij, name):
    spawn.restore_session(name, rt.sessions[name]['cwd'])
    return zellij[-1][1]


def attached(name):
    """The layout a terminal attaching to NAME starts it from."""
    return Path(spawn.terminal_command(name, '/layout.kdl')[-3]).read_text()


def test_layout_renders_each_shape():
    one = spawn.layout('/w', 'agent', ONE)
    assert 'agent' in one and 'htop' not in one and one.count('split_direction') == 0
    three = spawn.layout('/w', 'agent', THREE)
    assert htop(three) and 'pane size="70%"' in three and 'size="30%"' in three
    assert spawn.layout('/w', 'agent') == three
    custom = spawn.layout('/w', None, {'agent_width': 60, 'side': [{'command': 'tail -f "a.log"'}]})
    assert 'args "-c" "tail -f \\"a.log\\""' in custom and 'size="40%"' in custom and 'cwd="/w"' in custom
    assert 'cwd=' not in spawn.layout(None, None, ONE)


def test_a_bare_layout_of_three_matches_the_shipped_default():
    shipped = (Path(__file__).resolve().parents[3] / 'config/layout.kdl').read_text()
    assert spawn.layout(None, None, THREE).split() == shipped.split()


@pytest.mark.asyncio
async def test_a_child_is_spawned_resumed_and_restored_with_one_pane(rt, zellij, home):
    await rt.ensure('pm', 'local', str(home))
    name, text = await spawned(rt, zellij, 'pm')
    assert not htop(text)
    assert not htop(restored(rt, zellij, name))  # nothing to resume yet
    resumable(name, home)
    again = restored(rt, zellij, name)
    assert not htop(again) and 'claude --resume' in again


@pytest.mark.asyncio
@pytest.mark.parametrize('parent,args', [('pm', {'workflow': 'pm'}), (None, {})])
async def test_a_pm_and_a_hand_spawned_session_keep_three_panes(rt, zellij, home, parent, args):
    await rt.ensure('pm', 'local', str(home))
    name, text = await spawned(rt, zellij, parent, **args)
    assert htop(text) and htop(restored(rt, zellij, name))
    resumable(name, home)
    assert htop(restored(rt, zellij, name))


@pytest.mark.asyncio
async def test_a_hand_started_session_takes_the_manual_setting(rt, zellij, home):
    settings_registry.update({'sessions.layouts': {'manual': 'one'}})
    await rt.ensure('mine', 'local', str(home))
    assert not htop(attached('mine'))
    assert not htop(restored(rt, zellij, 'mine'))
    resumable('mine', home)
    assert not htop(restored(rt, zellij, 'mine'))


@pytest.mark.asyncio
async def test_a_changed_setting_or_a_gateway_restart_leaves_a_session_as_created(rt, zellij, home):
    await rt.ensure('pm', 'local', str(home))
    name, _ = await spawned(rt, zellij, 'pm')
    settings_registry.update({'sessions.layouts': {'child': 'three'}})
    (Path(store.session_dir(name)) / 'panes.json').unlink()
    again = runtime.Runtime()
    again.to_restore = [name]
    await again.restore()  # the gateway entry writes the record again
    assert zellij[-1][0] == name and not htop(zellij[-1][1])


@pytest.mark.asyncio
async def test_an_existing_session_keeps_the_default_layout_file(rt, zellij, home):
    rt.sessions['old'] = {'name': 'old', 'port': 7695, 'connection': 'disconnected', 'environment': 'local',
                          'target': {'type': 'local'}, 'cwd': str(home)}
    settings_registry.update({'sessions.layouts': {'manual': 'one'}})
    await rt.ensure('old', 'local', str(home))
    assert agent_state.read_panes('old') is None
    assert spawn.terminal_command('old', '/layout.kdl')[-3] == '/layout.kdl'


@pytest.mark.asyncio
async def test_a_successor_keeps_its_predecessors_layout(rt, zellij, home):
    await rt.ensure('pm', 'local', str(home))
    name, _ = await spawned(rt, zellij, 'pm')
    store.clear_parent(name)  # a top-level session would otherwise count as hand-started
    result = await succession._spawn_successor(rt, name, {})
    assert not htop(dict(zellij)[result['name']])
