"""`dotfiles-status` and `stats`: the gateway's answers to sessions on a target. Both only read."""
import asyncio
import json
import subprocess
import threading
import time
from pathlib import Path

import pytest

from devbox.cli import cli
from devbox.install import release
from devbox.runtime import runtime
from devbox.store import devbox_store as store, settings_registry, stats_collector


@pytest.fixture
def gateway(state, monkeypatch):
    monkeypatch.setenv('HOME', str(state))
    monkeypatch.setenv('DEVBOX_CONFIG', str(state / 'config.toml'))
    checkout = state / 'dots'
    subprocess.run(['git', 'init', '-q', str(checkout)], check=True)
    (checkout / 'install.sh').write_text('#!/bin/sh\n')
    settings_registry.update({'dotfiles.path': str(checkout)})
    rt = runtime.Runtime()
    rt.sessions['s1'] = {}
    return rt


def ask(rt, operation, args):
    return asyncio.run(rt.operation('s1', operation, args, restricted=False))


@pytest.mark.parametrize('operation', ['dotfiles-sync', 'dotfiles-install', 'dotfiles', 'settings'])
def test_the_relay_refuses_anything_that_changes_dotfiles(gateway, monkeypatch, operation):
    monkeypatch.setattr(gateway.dotfiles, 'start', lambda *a: pytest.fail('started a job'))
    with pytest.raises(ValueError, match='Unknown operation'):
        ask(gateway, operation, {'path': str(Path.home() / 'dots')})


def test_a_dotfiles_status_request_cannot_start_a_sync(gateway, monkeypatch):
    monkeypatch.setattr(gateway.dotfiles, 'start', lambda *a: pytest.fail('started a job'))
    found = ask(gateway, 'dotfiles-status', {'kind': 'sync', 'sync': True, 'path': str(Path.home() / 'dots')})
    assert found['files'] == ['install.sh']


@pytest.mark.parametrize('running,shown', [
    ({'kind': 'sync', 'step': 'pull', 'output': 'secret'}, {'running': {'step': 'pull'}}),
    (None, {'last': {'kind': 'sync', 'message': 'ok'}})])
def test_dotfiles_status_sends_only_what_the_command_prints(gateway, monkeypatch, running, shown):
    async def summary():
        return {'text': 'Up to date.', 'path': '/home/u/dots', 'files': [], 'file_count': 0, 'checked_at': 5,
                'running': running, 'last': {'kind': 'sync', 'message': 'ok', 'installer': {'output': 'secret'}}}

    monkeypatch.setattr(gateway.dotfiles, 'summary', summary)
    assert ask(gateway, 'dotfiles-status', {}) == {
        'text': 'Up to date.', 'files': [], 'file_count': 0, 'checked_at': 5, **shown}


def test_stats_leaves_out_the_days_unless_asked(gateway):
    assert 'days' not in ask(gateway, 'stats', {'since': 3, 'install': None})
    assert len(ask(gateway, 'stats', {'since': 3, 'days': True})['days']) == 3


def test_stats_too_large_to_relay_is_refused(gateway, monkeypatch):
    monkeypatch.setattr(stats_collector, 'report', lambda *a: {'days': ['x' * 600_000], 'summary': {}})
    with pytest.raises(ValueError, match='shorter --since'):
        ask(gateway, 'stats', {'days': True})
    assert ask(gateway, 'stats', {})['summary'] == {}


def test_the_helper_announces_the_gateway_reads():
    assert 'gateway-read' in release.FEATURES


def serve_one_request(rt):
    """Answer the next request the CLI queued, as Runtime._relay does."""
    queue = Path(store.state_dir()) / 'requests'
    for _ in range(500):
        for path in queue.glob('*.json'):
            queued = json.loads(path.read_text())
            try:
                answer = ask(rt, queued['operation'], queued['args'])
            except ValueError as exc:
                answer = {'error': str(exc)}
            (queue / (queued['id'] + '.response')).write_text(json.dumps(answer))
            return
        time.sleep(.01)


@pytest.mark.parametrize('argv,printed', [(['dotfiles', 'status'], '  install.sh'), (['stats'], 'Status tick')])
def test_a_command_crosses_the_helper_queue(gateway, state, monkeypatch, capsys, argv, printed):
    monkeypatch.setenv('DEVBOX_REMOTE', '1')
    monkeypatch.setenv('DEVBOX_SESSION', 's1')
    monkeypatch.setattr(cli, 'current_session', lambda explicit=None: {'session': 's1'})
    monkeypatch.setattr('sys.argv', ['cli.py', 'devbox', *argv])
    gateway_side = threading.Thread(target=serve_one_request, args=(gateway,), daemon=True)
    gateway_side.start()
    try:
        cli.main()
    except SystemExit as exc:
        assert not exc.code
    gateway_side.join(5)
    assert printed in capsys.readouterr().out
