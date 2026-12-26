import gzip
import os
import shutil
import signal
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / 'scripts' / 'devbox-backup.sh'
DASH = shutil.which('dash')
needs_dash = pytest.mark.skipif(not DASH, reason='dash is not installed')


def _has_gnu_tar():
    """The script runs tar inside the devbox image, so GNU's. macOS bsdtar exits 1, not 2, for a
    missing name, which --live reads as a file that changed."""
    return 'GNU tar' in subprocess.run(['tar', '--version'], capture_output=True, text=True).stdout


needs_gnu_tar = pytest.mark.skipif(not _has_gnu_tar(), reason='tar is not GNU tar')

# MOCK_SIGNAL_ON names a call during which the whole process group is signalled, as Ctrl-C does.
SIGNAL_HOOK = r'''[ -z "$MOCK_SIGNAL_ON" ] || case "$*" in *"$MOCK_SIGNAL_ON"*) kill -"$MOCK_SIGNAL" 0 ;; esac
'''

# A workers-like Deployment: two PVCs, mounted at /data and /workspace.
# Each call is logged on one line, since the script sent into the pod spans several.
# With MOCK_VOLUME set, `exec` really runs that script, against a local directory.
MOCK_KUBECTL = r'''#!/bin/sh
printf '%s' "$*" | tr '\n' ' ' >> "$MOCK_LOG"
echo >> "$MOCK_LOG"
''' + SIGNAL_HOOK + r'''case "$*" in
  *"get application"*) echo '{"selfHeal":true}' ;;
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
''' + SIGNAL_HOOK + r'''case "$1" in
  inspect) case "$*" in *Mounts*) echo devbox-data ;; *) echo img ;; esac ;;
  run) [ -z "$MOCK_RUN_RC" ] || exit "$MOCK_RUN_RC"; echo data | gzip ;;
esac
exit 0
'''


def run(tmp_path, args, target='k8s', command=('sh', str(SCRIPT)), popen=None, **env_extra):
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir(exist_ok=True)
    for name, text in [('kubectl', MOCK_KUBECTL), ('docker', MOCK_DOCKER)]:
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)
    log = tmp_path / 'calls.log'
    env = {**os.environ, 'PATH': f'{bin_dir}:{os.environ["PATH"]}', 'MOCK_LOG': str(log),
           'MOCK_POD': 'devbox-workers-abc', 'HOME': str(tmp_path), **env_extra}
    result = subprocess.run([*command, target, *args], env=env, capture_output=True, text=True,
                            timeout=60, **(popen or {}))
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


def default_signals():
    """A pytest started in the background may pass these on ignored, and sh can't trap those."""
    for number in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
        signal.signal(number, signal.SIG_DFL)


def interrupt(tmp_path, args, on, signal_name='INT', command=(DASH, str(SCRIPT)), **kwargs):
    """Run under dash in its own process group and signal that group during the call `on`."""
    return run(tmp_path, args, command=command, MOCK_SIGNAL_ON=on, MOCK_SIGNAL=signal_name,
               popen={'start_new_session': True, 'preexec_fn': default_signals}, **kwargs)


def scale_ups(calls):
    return [c for c in calls if '--replicas=1' in c]


def sync_paused(calls):
    """One entry per Argo CD patch: True for a pause, False for a restore."""
    return ['null' in c for c in calls if ' patch application ' in c]


@needs_dash
@pytest.mark.parametrize('signal_name', ['INT', 'TERM', 'HUP'])
def test_interrupted_backup_restarts_devbox_and_leaves_no_directory(tmp_path, signal_name):
    out = tmp_path / 'out'
    result, calls = interrupt(tmp_path, ['backup', '--argo-app', 'devbox', '-o', str(out)], ' exec ', signal_name)
    assert result.returncode > 0, result.stderr
    assert len(scale_ups(calls)) == 1
    assert sync_paused(calls) == [True, False]
    assert any('delete pod' in c and '--wait=false' in c for c in calls)
    assert not out.exists()


@needs_dash
@pytest.mark.parametrize('during', ['run --rm', 'stop devbox'])
def test_interrupted_docker_backup_starts_the_container(tmp_path, during):
    out = tmp_path / 'out'
    result, calls = interrupt(tmp_path, ['backup', '-o', str(out)], during, target='docker')
    assert result.returncode > 0, result.stderr
    assert calls[-2:] == ['stop devbox', 'start devbox']
    assert calls.count('start devbox') == 1
    assert not out.exists()


@needs_dash
def test_second_interrupt_does_not_cut_cleanup_short(tmp_path):
    # A failed copy starts the cleanup, and the signal arrives while it scales back up.
    result, calls = interrupt(tmp_path, ['backup', '--argo-app', 'devbox', '-o', str(tmp_path / 'out')],
                              '--replicas=1', MOCK_EXEC_RC='1')
    assert result.returncode > 0, result.stderr
    assert any('rollout status' in c for c in calls)
    assert sync_paused(calls) == [True, False]


@needs_dash
@pytest.mark.parametrize('target,during,restart', [('k8s', ' exec ', '--replicas=1'),
                                                  ('docker', 'run --rm', 'start devbox')])
def test_interrupt_that_also_kills_the_log_reader_still_restarts(tmp_path, target, during, restart):
    # `devbox-backup.sh ... 2>&1 | tee log`: Ctrl-C ends tee, so every later message fails.
    piped = ('sh', '-c', 'trap : INT; "$@" 2>&1 | cat >/dev/null', 'sh', DASH, str(SCRIPT))
    _, calls = interrupt(tmp_path, ['backup', '-o', str(tmp_path / 'out')], during, command=piped, target=target)
    assert any(restart in c for c in calls)
    assert not (tmp_path / 'out').exists()


@needs_dash
def test_interrupted_restore_keeps_devbox_stopped_and_says_how_to_go_on(tmp_path):
    out = tmp_path / 'out'
    assert run(tmp_path, ['backup', '-o', str(out)])[0].returncode == 0
    (tmp_path / 'calls.log').unlink()
    result, calls = interrupt(tmp_path, ['restore', str(out), '--argo-app', 'devbox'], ' exec -i ')
    assert result.returncode > 0
    assert not scale_ups(calls)
    assert sync_paused(calls) == [True]
    assert 'restore did not finish' in result.stderr
    assert 'scale deployment devbox --replicas=1' in result.stderr


@needs_dash
def test_interrupted_docker_restore_keeps_the_container_stopped(tmp_path):
    out = tmp_path / 'out'
    assert run(tmp_path, ['backup', '-o', str(out)], target='docker')[0].returncode == 0
    (tmp_path / 'calls.log').unlink()
    result, calls = interrupt(tmp_path, ['restore', str(out)], 'run --rm', target='docker')
    assert result.returncode > 0
    assert 'start devbox' not in calls
    assert 'devbox stays stopped on partly restored volumes' in result.stderr


@needs_gnu_tar
@pytest.mark.parametrize('mode', [[], ['--live']])
def test_backup_fails_when_find_cannot_list_a_volume(tmp_path, mode):
    volume = tmp_path / 'volume'
    volume.mkdir()
    (volume / 'file').write_text('x')
    (tmp_path / 'bin').mkdir()
    find = tmp_path / 'bin' / 'find'
    find.write_text("#!/bin/sh\nprintf './file\\0'\nexit 1\n")
    find.chmod(0o755)
    out = tmp_path / 'out'
    result, _ = run(tmp_path, ['backup', *mode, '-o', str(out)], MOCK_VOLUME=str(volume))
    assert result.returncode != 0
    assert 'archiving devbox failed (exit 2)' in result.stderr
    assert not out.exists()
