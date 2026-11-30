import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / 'scripts' / 'devbox-backup.sh'

# A workers-like Deployment: two PVCs, mounted at /data and /workspace.
MOCK_KUBECTL = r'''#!/bin/sh
echo "$*" >> "$MOCK_LOG"
case "$*" in
  *"get deployment"*"volumeMounts"*) printf 'data=/data\nworkspace=/workspace\n' ;;
  *"get deployment"*".volumes[*]}{.name}"*) printf 'data=devbox\nworkspace=devbox-workspace\n' ;;
  *"get deployment"*"persistentVolumeClaim.claimName"*) printf 'devbox\ndevbox-workspace\n' ;;
  *"get deployment"*"spec.replicas"*) echo 1 ;;
  *"get deployment"*"containers[0].image"*) echo img ;;
  *"get deployment"*"containers[0].name"*) echo workers ;;
  *"get deployment"*"go-template"*) echo app=devbox-workers ;;
  *"get pod"*"items[0]"*) echo "$MOCK_POD" ;;
  *" exec "*) [ -z "$MOCK_EXEC_RC" ] || exit "$MOCK_EXEC_RC"; echo data ;;
esac
exit 0
'''


def run(tmp_path, args, **env_extra):
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir(exist_ok=True)
    kubectl = bin_dir / 'kubectl'
    kubectl.write_text(MOCK_KUBECTL)
    kubectl.chmod(0o755)
    log = tmp_path / 'calls.log'
    env = {**os.environ, 'PATH': f'{bin_dir}:{os.environ["PATH"]}', 'MOCK_LOG': str(log),
           'MOCK_POD': 'devbox-workers-abc', 'HOME': str(tmp_path), **env_extra}
    result = subprocess.run(['sh', str(SCRIPT), 'k8s', *args], env=env, capture_output=True, text=True)
    return result, (log.read_text().splitlines() if log.exists() else [])


def test_default_backup_stops_the_deployment_and_records_it(tmp_path):
    out = tmp_path / 'out'
    result, calls = run(tmp_path, ['backup', '-d', 'devbox-workers', '-o', str(out)])
    assert result.returncode == 0, result.stderr
    assert any('--replicas=0' in c for c in calls)
    assert (out / 'MANIFEST').read_text() == 'deployment=devbox-workers\nmode=quiescent\n'
    assert 'MANIFEST' in (out / 'SHA256SUMS').read_text()


def test_live_backup_never_scales_and_archives_in_the_pod(tmp_path):
    out = tmp_path / 'out'
    result, calls = run(tmp_path, ['backup', '--live', '-d', 'devbox-workers', '-o', str(out)])
    assert result.returncode == 0, result.stderr
    assert not any(' scale ' in c or 'apply' in c or 'delete' in c for c in calls)
    execs = [c for c in calls if ' exec ' in c]
    assert [c.split(' -- ')[0].split('exec ')[1] for c in execs] == ['devbox-workers-abc -c workers'] * 2
    assert [c.rsplit(' ', 1)[1] for c in execs] == ['/data', '/workspace']
    assert (out / 'MANIFEST').read_text() == 'deployment=devbox-workers\nmode=live\n'
    assert (out / 'devbox.tar.gz').exists() and (out / 'devbox-workspace.tar.gz').exists()


def test_live_backup_tolerates_a_file_changing_but_not_a_failure(tmp_path):
    result, _ = run(tmp_path, ['backup', '--live', '-o', str(tmp_path / 'a')], MOCK_EXEC_RC='1')
    assert result.returncode == 0, result.stderr
    assert 'changed while it was copied' in result.stderr
    result, _ = run(tmp_path, ['backup', '--live', '-o', str(tmp_path / 'b')], MOCK_EXEC_RC='2')
    assert result.returncode != 0


def test_live_needs_a_running_pod_and_rejects_argo_flags(tmp_path):
    result, _ = run(tmp_path, ['backup', '--live', '-o', str(tmp_path / 'a')], MOCK_POD='')
    assert result.returncode != 0 and 'no running pod' in result.stderr
    result, calls = run(tmp_path, ['backup', '--live', '--argo-app', 'x', '-o', str(tmp_path / 'b')])
    assert result.returncode != 0
    assert not any(' exec ' in c for c in calls)


def test_restore_checks_the_deployment_and_flags_live(tmp_path):
    out = tmp_path / 'out'
    assert run(tmp_path, ['backup', '--live', '-d', 'devbox-workers', '-o', str(out)])[0].returncode == 0
    result, calls = run(tmp_path, ['restore', str(out), '-d', 'devbox'])
    assert result.returncode != 0 and "backup of 'devbox-workers'" in result.stderr
    assert not any('--replicas=0' in c for c in calls)
    result, _ = run(tmp_path, ['restore', str(out), '-d', 'devbox-workers'])
    assert result.returncode == 0, result.stderr
    assert 'live backup' in result.stderr


def test_restore_of_a_backup_without_manifest_still_works(tmp_path):
    out = tmp_path / 'out'
    assert run(tmp_path, ['backup', '-o', str(out)])[0].returncode == 0
    (out / 'MANIFEST').unlink()
    (out / 'SHA256SUMS').write_text(subprocess.run(
        'sha256sum -- *.tar.gz', shell=True, cwd=out, capture_output=True, text=True).stdout)
    result, _ = run(tmp_path, ['restore', str(out)])
    assert result.returncode == 0, result.stderr
