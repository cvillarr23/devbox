#!/usr/bin/env python3
"""Check a disposable container started with bin/worker-entrypoint."""
import argparse
import json
import subprocess
import time


def sh(container, script, check=True):
    return subprocess.run(['docker', 'exec', container, 'sh', '-c', script], capture_output=True, text=True, check=check)


def main(container):
    for _ in range(60):
        if sh(container, 'worker-ready', check=False).returncode == 0:
            break
        time.sleep(.5)
    else:
        raise RuntimeError('Worker did not become ready')
    print('Worker readiness probe: passed')
    processes = sh(container, 'ps -eo args').stdout
    for unwanted in ('server.py', 'ttyd', 'chrome', 'Xvfb'):
        assert unwanted not in processes, (unwanted, processes)
    assert 'sleep infinity' in processes, processes
    print('No server, ttyd or Chrome: passed')
    assert sh(container, 'cat /proc/1/comm').stdout.strip() == 'tini'
    orphan = sh(container, '(sleep 0.2 >/dev/null 2>&1 & echo $!)').stdout.strip()
    time.sleep(1)
    assert sh(container, f'test -e /proc/{orphan}', check=False).returncode != 0, 'orphan was not reaped'
    print('tini is process 1 and reaps orphans: passed')
    user_status = '$HOME/.local/share/devbox/devbox-status'
    sh(container, 'mkdir -p "$DEVBOX_STATE_DIR/sessions/smoke"')  # the gateway makes it at session start; hooks never do
    for pane, agent in (('1', 'claude'), ('2', 'codex')):
        payload = json.dumps({'hook_event_name': 'UserPromptSubmit', 'session_id': agent})
        for script in ('/opt/devbox/app/devbox-status', user_status):
            sh(container, f"echo '{payload}' | ZELLIJ_SESSION_NAME=smoke ZELLIJ_PANE_ID={pane} python3 {script} hook --agent {agent}")
    listed = sh(container, 'ls "$DEVBOX_STATE_DIR/sessions/smoke/agents"').stdout.split()
    records = sorted(r for r in listed if not r.endswith('.signals.json'))  # a prompt also writes the pane's signals
    assert records == ['1.json', '2.json'], records
    print('One agent record per pane for Claude and Codex: passed')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--container', default='devbox-worker-ci')
    main(parser.parse_args().container)
