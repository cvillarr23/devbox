import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / 'app'


@pytest.fixture
def worker(tmp_path):
    """A home with the helper installed the way bin/worker-entrypoint does it."""
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    (bin_dir / 'zellij').write_text('#!/bin/sh\n')
    (bin_dir / 'zellij').chmod(0o755)
    home = tmp_path / 'home'
    home.mkdir()
    env = {'PATH': f'{bin_dir}:{os.environ["PATH"]}', 'HOME': str(home), 'DEVBOX_STATE_DIR': str(tmp_path / 'state'),
           'DEVBOX_WORKER_READY_FILE': str(tmp_path / 'worker-ready')}
    archive = subprocess.run(
        [sys.executable, '-c', 'import sys; sys.path.insert(0, %r); from devbox.install import bootstrap; print(bootstrap.archive())' % str(APP)],
        capture_output=True, text=True, check=True, env=env).stdout
    subprocess.run([sys.executable, str(APP / 'remote_install.py'), '1'], input=archive, text=True, check=True, env=env, capture_output=True)
    Path(env['DEVBOX_WORKER_READY_FILE']).touch()  # what the entrypoint does after the install
    return env


def hook(env, script, agent, pane, event):
    env = {**env, 'ZELLIJ_SESSION_NAME': 'w1', 'ZELLIJ_PANE_ID': str(pane)}
    subprocess.run([sys.executable, str(script), 'hook', '--agent', agent], input=json.dumps({'hook_event_name': event, 'session_id': f'{agent}-{pane}'}),
                   text=True, env=env, check=True, capture_output=True)


@pytest.mark.parametrize('agent,pane', [('claude', 1), ('codex', 2)])
def test_managed_and_user_hooks_make_one_record_per_pane(worker, agent, pane):
    managed = APP / 'devbox-status'
    (Path(worker['DEVBOX_STATE_DIR']) / 'sessions/w1').mkdir(parents=True)  # as the gateway does at session start; hooks never make it
    user = Path(worker['HOME']) / '.local/share/devbox/devbox-status'
    assert user.exists()
    for script in (managed, user):
        hook(worker, script, agent, pane, 'UserPromptSubmit')
    records = [r for r in (Path(worker['DEVBOX_STATE_DIR']) / 'sessions/w1/agents').glob('*.json') if not r.name.endswith('.signals.json')]
    assert [r.name for r in records] == [f'{pane}.json']
    assert json.loads(records[0].read_text())['agent'] == agent


def test_ready_probe(worker):
    probe = ROOT / 'bin/worker-ready'
    assert subprocess.run([str(probe)], env=worker).returncode == 0
    env = {**worker, 'PATH': '/usr/bin:/bin'}
    shell = subprocess.run([str(probe)], env={**env, 'PATH': str(Path(worker['HOME']))}, capture_output=True)
    assert shell.returncode != 0


def test_not_ready_until_this_start_installed(worker):
    """A helper left on the home volume by an earlier start isn't enough."""
    Path(worker['DEVBOX_WORKER_READY_FILE']).unlink()
    assert subprocess.run([str(ROOT / 'bin/worker-ready')], env=worker).returncode != 0
