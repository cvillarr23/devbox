import gzip
import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / 'scripts' / 'devbox-backup.sh'

# A workers-like Deployment: two PVCs, mounted at /data and /workspace.
# Each call is logged on one line, since the script sent into the pod spans several.
# With MOCK_VOLUME set, `exec` really runs that script, against a local directory.
MOCK_KUBECTL = r'''#!/bin/sh
printf '%s' "$*" | tr '\n' ' ' >> "$MOCK_LOG"
echo >> "$MOCK_LOG"
case "$*" in
  *"get deployment"*"volumeMounts"*) printf 'data=/data\nworkspace=/workspace\n' ;;
  *"get deployment"*".volumes[*]}{.name}"*) printf 'data=devbox\nworkspace=devbox-workspace\n' ;;
  *"get deployment"*"persistentVolumeClaim.claimName"*) printf 'devbox\ndevbox-workspace\n' ;;
  *"get deployment"*"spec.replicas"*) echo 1 ;;
  *"get deployment"*"containers[0].image"*) echo img ;;
  *"get deployment"*"containers[0].name"*) echo workers ;;
  *"get deployment"*"go-template"*) echo app=devbox-workers ;;
  *"get pod"*"items[0]"*) echo "$MOCK_POD" ;;
  *" exec -i "*) cat >/dev/null ;;
  *" exec "*)
    [ -z "$MOCK_EXEC_RC" ] || exit "$MOCK_EXEC_RC"
    if [ -n "$MOCK_VOLUME" ]; then
      while [ "$1" != -- ]; do shift; done
      exec sh -c "$4" sh "$MOCK_VOLUME" "$7"
    fi
    case "$MOCK_ARCHIVE" in
      empty) ;;
      truncated) echo data | gzip | head -c 12 ;;
      *) echo data | gzip ;;
    esac ;;
esac
exit 0
'''

# Stands in for the pod's tar: a complete archive, then the exit status under test.
MOCK_TAR = r'''#!/bin/sh
cat >/dev/null
echo data | gzip
exit "$MOCK_TAR_RC"
'''

# One container with one volume.
MOCK_DOCKER = r'''#!/bin/sh
echo "$*" >> "$MOCK_LOG"
case "$1" in
  inspect) case "$*" in *Mounts*) echo devbox-data ;; *) echo img ;; esac ;;
  run) [ -z "$MOCK_RUN_RC" ] || exit "$MOCK_RUN_RC"; echo data | gzip ;;
esac
exit 0
'''


def run(tmp_path, args, target='k8s', **env_extra):
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir(exist_ok=True)
    for name, text in [('kubectl', MOCK_KUBECTL), ('docker', MOCK_DOCKER)]:
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)
    log = tmp_path / 'calls.log'
    env = {**os.environ, 'PATH': f'{bin_dir}:{os.environ["PATH"]}', 'MOCK_LOG': str(log),
           'MOCK_POD': 'devbox-workers-abc', 'HOME': str(tmp_path), **env_extra}
    result = subprocess.run(['sh', str(SCRIPT), target, *args], env=env, capture_output=True, text=True)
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
    assert [c.split()[-2:] for c in execs] == [['/data', 'devbox'], ['/workspace', 'devbox-workspace']]
    assert (out / 'MANIFEST').read_text() == 'deployment=devbox-workers\nmode=live\n'
    assert (out / 'devbox.tar.gz').exists() and (out / 'devbox-workspace.tar.gz').exists()


def test_live_backup_fails_when_exec_is_refused(tmp_path):
    out = tmp_path / 'out'
    result, _ = run(tmp_path, ['backup', '--live', '-o', str(out)], MOCK_EXEC_RC='1')
    assert result.returncode != 0
    assert 'archiving devbox failed (exit 1)' in result.stderr
    assert not out.exists()
    assert result.stdout == ''


def run_live_with_tar(tmp_path, tar_rc):
    volume = tmp_path / 'volume'
    volume.mkdir()
    (volume / 'file').write_text('x')
    (tmp_path / 'bin').mkdir()
    (tmp_path / 'bin' / 'tar').write_text(MOCK_TAR)
    (tmp_path / 'bin' / 'tar').chmod(0o755)
    return run(tmp_path, ['backup', '--live', '-o', str(tmp_path / 'out')],
               MOCK_VOLUME=str(volume), MOCK_TAR_RC=tar_rc)


def test_live_backup_keeps_the_archive_of_a_file_that_changed(tmp_path):
    result, _ = run_live_with_tar(tmp_path, '1')
    assert result.returncode == 0, result.stderr
    assert 'devbox-workspace changed while it was copied' in result.stderr
    archive = tmp_path / 'out' / 'devbox-workspace.tar.gz'
    assert gzip.decompress(archive.read_bytes()) == b'data\n'


def test_live_backup_fails_when_tar_fails(tmp_path):
    result, _ = run_live_with_tar(tmp_path, '2')
    assert result.returncode != 0
    assert 'archiving devbox failed (exit 2)' in result.stderr
    assert not (tmp_path / 'out').exists()


@pytest.mark.parametrize('archive', ['empty', 'truncated'])
def test_live_backup_rejects_an_incomplete_archive(tmp_path, archive):
    out = tmp_path / 'out'
    result, _ = run(tmp_path, ['backup', '--live', '-o', str(out)], MOCK_ARCHIVE=archive)
    assert result.returncode != 0
    assert 'archiving devbox failed' in result.stderr
    assert not out.exists()


def test_stopped_backup_failure_removes_the_directory_and_restarts(tmp_path):
    out = tmp_path / 'out'
    result, calls = run(tmp_path, ['backup', '-o', str(out)], MOCK_EXEC_RC='1')
    assert result.returncode != 0
    assert 'archiving devbox failed (exit 1)' in result.stderr
    assert not out.exists()
    assert any('--replicas=1' in c for c in calls)


def test_docker_backup_keeps_a_finished_backup(tmp_path):
    out = tmp_path / 'out'
    result, calls = run(tmp_path, ['backup', '-o', str(out)], target='docker')
    assert result.returncode == 0, result.stderr
    assert 'devbox-data.tar.gz' in (out / 'SHA256SUMS').read_text()
    assert 'start devbox' in calls


def test_docker_backup_failure_removes_the_directory_and_restarts(tmp_path):
    out = tmp_path / 'out'
    result, calls = run(tmp_path, ['backup', '-o', str(out)], target='docker', MOCK_RUN_RC='1')
    assert result.returncode != 0
    assert 'archiving devbox-data failed (exit 1)' in result.stderr
    assert not out.exists()
    assert 'start devbox' in calls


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
