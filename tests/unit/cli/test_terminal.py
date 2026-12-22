"""terminal.py, the command behind every session's ttyd, and the options its pages get."""
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.runtime import runtime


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
