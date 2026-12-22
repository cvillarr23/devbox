"""The launchers at app/ (and the helper bundle's root) keep working at the paths outside callers use."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from test_worker_entrypoint import APP, worker  # noqa: F401  (fixture)


def helper(env):
    return Path(env['HOME']) / '.local/share/devbox'


def run(args, env, **kwargs):
    return subprocess.run([sys.executable, *args], env=env, capture_output=True, text=True, timeout=30, **kwargs)


def test_installed_remote_answers_rpc_under_safe_path(worker):
    """PYTHONSAFEPATH leaves the script's directory off sys.path; the launcher puts it back."""
    result = run([str(helper(worker) / 'remote.py'), 'rpc'], {**worker, 'PYTHONSAFEPATH': '1'},
                 input=json.dumps({'operation': 'hello'}) + '\n')
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout.splitlines()[0])['protocol']


def test_installed_bootstrap_prints_usage_under_safe_path(worker):
    result = run([str(helper(worker) / 'bootstrap.py')], {**worker, 'PYTHONSAFEPATH': '1'})
    assert result.returncode == 1
    assert 'usage: bootstrap.py --remove' in result.stderr


def test_old_helper_code_still_imports_launchers_by_their_flat_names(worker):
    """A helper process started before an upgrade keeps its old cli.py, diagnostics.py and spawn.py,
    which import remote and bootstrap by name and use these attributes, private ones included."""
    code = ('import sys; sys.path.insert(0, %r); import remote, bootstrap; '
            'print(remote.queue_request.__name__, bootstrap.managed_link.__name__, '
            'bootstrap._backup_once.__name__, bootstrap._write_atomic.__name__)' % str(helper(worker)))
    result = run(['-c', code], worker)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ['queue_request', 'managed_link', '_backup_once', '_write_atomic']


@pytest.mark.parametrize('launcher', ['native_install.py', 'release_gate.py'])
def test_app_launchers_run_under_safe_path(launcher):
    result = run([str(APP / launcher), '--help'], {'PATH': '/usr/bin:/bin', 'PYTHONSAFEPATH': '1'})
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith('usage:')


def test_release_gate_runs_as_a_module_from_app():
    """The release-gate Jobs run `python -m release_gate` with app/ as the working directory."""
    result = run(['-m', 'release_gate', '--help'], {'PATH': '/usr/bin:/bin'}, cwd=APP)
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith('usage:')
