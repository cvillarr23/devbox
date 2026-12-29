"""terminal.py, the command behind every session's ttyd, and the options its pages get."""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.install import release
from devbox.remote import remote
from devbox.runtime import runtime, spawn


def test_a_remote_session_attaches_through_its_transport(tmp_path):
    """For an ssh session terminal.py execs ssh -tt ... attach NAME."""
    state = tmp_path / 'state'
    state.mkdir()
    (state / 'runtime.json').write_text(json.dumps({'far': {'name': 'far', 'cwd': '/w', 'target': {'type': 'ssh', 'host': 'box'}}}))
    bindir = tmp_path / 'bin'
    bindir.mkdir()
    out = tmp_path / 'argv'
    (bindir / 'ssh').write_text('#!/bin/sh\nprintf "%s\\n" "$@" > ' + str(out) + '\n')
    (bindir / 'ssh').chmod(0o755)
    env = {**os.environ, 'DEVBOX_STATE_DIR': str(state), 'PATH': str(bindir) + os.pathsep + os.environ['PATH']}
    subprocess.run([sys.executable, str(runtime.ROOT / 'terminal.py'), 'far'], env=env, check=True)
    argv = out.read_text().split('\n')
    assert '-tt' in argv and 'box' in argv
    assert 'attach far /w' in argv[-2] or ('attach' in argv[-2] and 'far' in argv[-2])


def test_a_local_session_finds_its_layout_and_devbox_open_beside_the_code(tmp_path):
    """No /opt/devbox: a native Mac install runs from wherever it was unpacked."""
    state = tmp_path / 'state'
    state.mkdir()
    (state / 'runtime.json').write_text(json.dumps({'near': {'name': 'near', 'cwd': str(tmp_path), 'target': {'type': 'local'}}}))
    bindir = tmp_path / 'bin'
    bindir.mkdir()
    out = tmp_path / 'argv'
    (bindir / 'zellij').write_text('#!/bin/sh\n[ "$1" = list-sessions ] && exit 0\n'
                                   '{ printf "%s\\n" "$@"; echo "BROWSER=$BROWSER"; echo "SHELL=$SHELL"; } >> ' + str(out) + '\n')
    (bindir / 'zellij').chmod(0o755)
    env = {**os.environ, 'DEVBOX_STATE_DIR': str(state), 'SHELL': '/bin/bash',
           'PATH': str(bindir) + os.pathsep + os.environ['PATH']}
    subprocess.run([sys.executable, str(runtime.ROOT / 'terminal.py'), 'near'], env=env, check=True)
    lines = out.read_text().splitlines()
    layout = lines[lines.index('--new-session-with-layout') + 1]
    assert Path(layout).is_file() and not layout.startswith('/opt/devbox')
    browser = next(line for line in lines if line.startswith('BROWSER='))[len('BROWSER='):]
    assert browser == str(runtime.ROOT.parent / 'bin/devbox-open')  # the repo's bin/ when no bundle bin/ exists
    assert 'SHELL=/bin/bash' in lines


def test_terminals_never_ask_before_leaving():
    args = runtime.ttyd_client_options()
    assert 'disableLeaveAlert=true' in args[1::2]


def test_terminals_never_flash_the_resize_overlay():
    args = runtime.ttyd_client_options()
    assert args[::2] == ['-t'] * (len(args) // 2) and 'disableResizeOverlay=true' in args[1::2]


def _session(tmp_path, target, programs):
    """A state folder with session `one` on TARGET, and PROGRAMS {name: shell script} first on PATH."""
    (tmp_path / 'runtime.json').write_text(json.dumps({'one': {'name': 'one', 'cwd': str(tmp_path), 'target': target}}))
    for name, script in programs.items():
        (tmp_path / name).write_text('#!/bin/sh\n' + script)
        (tmp_path / name).chmod(0o755)
    return {**os.environ, 'DEVBOX_STATE_DIR': str(tmp_path), 'PATH': str(tmp_path) + os.pathsep + os.environ['PATH']}


def _run_terminal(env, *args):
    return subprocess.run([sys.executable, str(runtime.ROOT / 'terminal.py'), 'one', *args], env=env,
                          capture_output=True, text=True, timeout=20)


def test_a_local_session_can_be_watched(tmp_path):
    env = _session(tmp_path, {'type': 'local'}, {'zellij': 'echo "$@"; exit 3\n'})
    done = _run_terminal(env, 'watch')
    assert done.stdout.splitlines()[-1].endswith(' watch one') and done.returncode == 3
    assert 'layout' not in done.stdout  # it never starts the session


def test_a_remote_session_is_watched_through_its_transport(tmp_path):
    env = _session(tmp_path, {'type': 'ssh', 'host': 'box'}, {'ssh': 'echo "$@"\n'})
    assert 'watch one' in _run_terminal(env, 'watch').stdout


@pytest.mark.parametrize('args', [('--help',), ('watch', 'more')])
def test_any_other_argument_attaches_as_usual(tmp_path, args):
    env = _session(tmp_path, {'type': 'ssh', 'host': 'box'}, {'ssh': 'echo "$@"\n'})
    assert 'attach one' in _run_terminal(env, *args).stdout


@pytest.mark.parametrize('sig', [signal.SIGHUP, signal.SIGTERM])
def test_a_watcher_that_ignores_the_hangup_is_ended(tmp_path, sig):
    pid_file = tmp_path / 'pid'
    env = _session(tmp_path, {'type': 'local'}, {
        'zellij': "trap '' HUP TERM\necho $$ > %s.new && mv %s.new %s\nexec sleep 30\n" % ((pid_file,) * 3)})
    terminal = subprocess.Popen([sys.executable, str(runtime.ROOT / 'terminal.py'), 'one', 'watch'], env=env)
    deadline = time.monotonic() + 15
    while not pid_file.exists() and time.monotonic() < deadline:
        time.sleep(.02)
    watcher = int(pid_file.read_text())
    terminal.send_signal(sig)
    terminal.wait(timeout=5)
    with pytest.raises(ProcessLookupError):
        os.kill(watcher, 0)


@pytest.mark.parametrize('said, can', [('zellij 0.41.2', False), ('zellij 0.43.9', False), ('zellij 0.44.0', True),
                                       ('zellij 0.46.2', True), ('zellij 1.0.0', True), ('', False)])
def test_watching_needs_zellij_0_44(tmp_path, monkeypatch, said, can):
    env = _session(tmp_path, {'type': 'local'}, {'zellij': 'echo "%s"\n' % said})
    monkeypatch.setenv('PATH', env['PATH'])
    assert spawn.can_watch() is can
    assert ('watch' in remote.rpc({'operation': 'hello'})['features']) is can
    assert 'watch' in release.FEATURES


def test_watching_without_zellij_is_not_offered(tmp_path, monkeypatch):
    monkeypatch.setenv('PATH', str(tmp_path))
    assert spawn.can_watch() is False


def test_attaching_to_a_running_session_imports_neither_the_runtime_nor_its_libraries(tmp_path):
    """Every terminal that opens pays for these imports before zellij starts."""
    env = _session(tmp_path, {'type': 'local'}, {
        'zellij': '[ "$1" = list-sessions ] && { echo "one [Created 1s ago]"; exit 0; }\necho "$@"\n'})
    done = _run_terminal({**env, 'PYTHONPROFILEIMPORTTIME': '1'})
    imported = {line.rsplit('|', 1)[-1].strip() for line in done.stderr.splitlines() if line.startswith('import time:')}
    assert done.stdout.strip().endswith('attach one'), done.stderr
    assert not imported & {'devbox.runtime.spawn', 'devbox.store.environments', 'asyncio', 'ssl', 'yaml'}
