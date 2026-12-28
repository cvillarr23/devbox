import asyncio
import io
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from devbox.cli import cli
from devbox.runtime.runtime import Runtime
from devbox.store import devbox_store as store

CLI = Path(__file__).resolve().parents[3] / 'app' / 'cli.py'


@pytest.fixture
def notes(state, monkeypatch, capsys):
    """`devbox-notes ARGS` in session s1, answered by the gateway's own `notes` operation."""
    monkeypatch.setenv('ZELLIJ_SESSION_NAME', 's1')
    monkeypatch.setenv('DEVBOX_REMOTE', '')
    monkeypatch.setattr(cli, 'HELPER', state / 'no-helper')  # never relay to the one this machine has

    def gateway(session, operation, args):
        rt = SimpleNamespace(sessions={session: {}}, OPERATIONS=Runtime.OPERATIONS)
        return asyncio.run(Runtime.operation(rt, session, operation, args))

    monkeypatch.setattr(cli, 'invoke', gateway)

    def run(*args, stdin=''):
        monkeypatch.setattr('sys.stdin', io.StringIO(stdin))
        monkeypatch.setattr('sys.argv', ['cli.py', 'devbox-notes', *args])
        cli.main()
        return capsys.readouterr().out

    return run


def test_append_and_cat(notes):
    notes('append', 'first')
    notes('append', '-', stdin='second\n')
    assert notes('cat') == 'first\nsecond\n'


def test_handoff_prints_the_session_switch(notes):
    assert notes('handoff') == 'on\n'
    store.update_meta('s1', {'handoff': 'off'})
    assert notes('handoff') == 'off\n'


def test_write_replaces_from_stdin(notes):
    notes('append', 'old')
    notes('write', stdin='new\n')
    assert notes('cat') == 'new\n'


def test_session_flag_overrides_env(notes):
    notes('--session', 'other', 'append', 'x')
    assert notes('cat') == ''
    assert notes('--session', 'other', 'cat') == 'x\n'


def test_path(notes, state):
    assert notes('path').strip() == str(state / 'state' / 'sessions' / 's1' / 'notes.md')


@pytest.mark.parametrize('args,env,message', [
    (['cat'], {}, 'ZELLIJ_SESSION_NAME'),
    (['--session', '../evil', 'cat'], {'ZELLIJ_SESSION_NAME': 's1'}, 'session'),
])
def test_a_missing_or_bad_session_is_an_error(tmp_path, args, env, message):
    env = {'PATH': os.environ['PATH'], 'HOME': str(tmp_path), 'DEVBOX_STATE_DIR': str(tmp_path / 'state'),
           'DEVBOX_SOCKET': str(tmp_path / 'absent.sock'), **env}
    result = subprocess.run([sys.executable, str(CLI), 'devbox-notes', *args], env=env, capture_output=True, text=True)
    assert result.returncode != 0
    assert message in result.stderr
