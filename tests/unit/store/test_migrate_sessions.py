"""devbox migrate-sessions over fake runtime state: both directions, dry run, refusals, backup."""
import io
import json
import sys
import os
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.store import environments
from devbox.store import migrate_sessions

POD = {'type': 'kubernetes', 'namespace': 'ns', 'selector': 'app=w', 'container': 'c', 'pod': 'w-1', 'pod_uid': 'u'}


DOWN = {'on': False}


def entry(port, env='local', connection='stopped', cwd='/workspace/p'):
    target = {'type': 'local'} if env == 'local' else dict(POD)
    return {'name': 'x', 'environment': env, 'cwd': cwd, 'port': port, 'target': target,
            'connection': connection, 'restore': False, 'restore_status': 'old'}


@pytest.fixture
def state(tmp_path, monkeypatch):
    for key in [k for k in __import__('os').environ if k.startswith('DEVBOX_')]:
        monkeypatch.delenv(key)
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path))
    (tmp_path / 'environments.yaml').write_text(
        'environments:\n  workers:\n    type: kubernetes\n    namespace: ns\n    selector: app=w\n    container: c\n')
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    monkeypatch.setenv('DEVBOX_SOCKET', str(tmp_path / 'none.sock'))
    calls = []

    async def resolve(config):
        calls.append(config)
        if DOWN['on']:
            raise ValueError('Expected one ready target pod, found 0')
        return {**config, 'pod': 'w-1', 'pod_uid': 'u'}
    DOWN['on'] = False
    monkeypatch.setattr(environments, 'resolve', resolve)
    path = tmp_path / 'runtime.json'
    path.write_text(json.dumps({'a': entry(7690), 'b': entry(7691), 'c': entry(7692, 'workers')}))
    return path


def go(*argv):
    out = io.StringIO()
    migrate_sessions.run(list(argv), out)
    return out.getvalue()


def load(path):
    return json.loads(path.read_text())


def test_forward_moves_local_sessions_and_keeps_port_and_cwd(state):
    text = go('--to', 'workers')
    data = load(state)
    for name, port in (('a', 7690), ('b', 7691)):
        e = data[name]
        assert (e['environment'], e['port'], e['cwd'], e['restore']) == ('workers', port, '/workspace/p', True)
        assert e['target']['pod'] == 'w-1' and 'restore_status' not in e
    assert 'a: local -> workers' in text and 'c: already workers' in text


def test_named_sessions_only(state):
    go('--to', 'workers', 'a')
    data = load(state)
    assert data['a']['environment'] == 'workers' and data['b']['environment'] == 'local'


def test_rollback_to_local(state):
    go('--to', 'local')
    e = load(state)['c']
    assert (e['environment'], e['target'], e['restore'], e['port']) == ('local', {'type': 'local'}, True, 7692)


def test_rollback_does_not_need_the_environment(state):
    DOWN['on'] = True
    go('--to', 'local')
    assert load(state)['c']['environment'] == 'local'


def test_rerun_is_a_noop(state):
    go('--to', 'workers')
    before = state.read_text()
    backups = len(list(state.parent.glob('runtime.json.*.bak')))
    assert 'Nothing to do' in go('--to', 'workers')
    assert state.read_text() == before
    assert len(list(state.parent.glob('runtime.json.*.bak'))) == backups


def test_dry_run_changes_nothing(state):
    before = state.read_text()
    text = go('--to', 'workers', '--dry-run')
    assert 'a: local -> workers' in text and 'Dry run' in text
    assert state.read_text() == before
    assert not list(state.parent.glob('*.bak'))


def test_backup_holds_the_original(state):
    before = state.read_text()
    go('--to', 'workers')
    (backup,) = state.parent.glob('runtime.json.*.bak')
    assert backup.read_text() == before


def test_unknown_environment_refused(state):
    with pytest.raises(ValueError, match='Unknown environment'):
        go('--to', 'nope')
    assert not list(state.parent.glob('*.bak'))


def test_unknown_session_refused(state):
    with pytest.raises(ValueError, match='Unknown session: zzz'):
        go('--to', 'workers', 'zzz')


def test_unreachable_environment_refused_unless_forced(state):
    DOWN['on'] = True
    before = state.read_text()
    with pytest.raises(ValueError, match='unreachable'):
        go('--to', 'workers')
    assert state.read_text() == before and not list(state.parent.glob('*.bak'))
    text = go('--to', 'workers', '--force')
    assert 'unreachable' in text and load(state)['a']['environment'] == 'workers'


def test_stored_connected_with_no_server_migrates(state, tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_SOCKET', str(tmp_path / 'none.sock'))
    data = load(state)
    data['a']['connection'] = 'connected'
    state.write_text(json.dumps(data))
    text = go('--to', 'workers')
    assert 'stored state connected' in text and load(state)['a']['environment'] == 'workers'


@pytest.mark.parametrize('force', [False, True])
def test_running_server_refused_even_with_force(state, short_dir, monkeypatch, force):
    import socket
    path = os.path.join(short_dir, 's.sock')
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
    server.listen(1)
    monkeypatch.setenv('DEVBOX_SOCKET', path)
    before = state.read_text()
    try:
        with pytest.raises(ValueError, match='stop devbox first'):
            go('--to', 'workers', *(['--force'] if force else []))
    finally:
        server.close()
    assert state.read_text() == before and not list(state.parent.glob('*.bak'))


def test_dry_run_reports_refusal_without_failing(state):
    DOWN['on'] = True
    assert 'Refusing' in go('--to', 'workers', '--dry-run')


def test_migrated_state_restores_through_runtime(state, monkeypatch):
    go('--to', 'workers')
    from devbox.runtime import runtime
    rt = runtime.Runtime()
    assert sorted(rt.to_restore) == ['a', 'b']  # c was already moved and is not marked
