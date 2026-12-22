"""`devbox ssh-elevated`: SSH with a key that lives only in OpenBao or Vault, behind bao-elevate.

The privileged key (for example one that can sudo on the host) is never mounted. With the
session's elevated token it is read from KV, written into a private temporary directory for the
length of one ssh run, then overwritten and removed. Pure Python and plain OpenSSH, so it
behaves the same on Linux, Docker Desktop for Mac and Kubernetes.
"""
import os
import signal
import subprocess
import tempfile

from devbox.secrets import bao_elevate
from devbox.secrets import secrets_config
from devbox.secrets.bao_elevate import ElevateError

NOT_CONFIGURED = (
    'ssh-elevated is not configured: pass --path or set DEVBOX_SSH_ELEVATED_PATH to the KV v2 '
    'path holding the key (fields id_ed25519 and known_hosts, optional config), '
    'for example secret/devbox-admin/ssh.')
REQUIRED = ('id_ed25519', 'known_hosts')


def kv_path(arg):
    path = (arg or os.environ.get('DEVBOX_SSH_ELEVATED_PATH', '')).strip().strip('/')
    if not path:
        raise ElevateError(NOT_CONFIGURED)
    return path


def read_token(session):
    try:
        with open(bao_elevate.token_path(session)) as f:
            return f.read().strip()
    except FileNotFoundError:
        raise ElevateError('no elevated token for this session; pass --reason to ask for one')


def read_key(token, path):
    """The KV v2 fields at PATH, read over HTTP with the elevated token."""
    addr = bao_elevate.bao_addr()
    headers = secrets_config.headers(token)
    mount = _kv_mount(addr, headers, path)
    status, resp = bao_elevate.http_json('GET', f'{addr}/v1/{mount}data/{path[len(mount):]}', headers, timeout=30)
    if status != 200:
        raise ElevateError(f'reading {path} failed ({status}): {bao_elevate.error_text(resp)}')
    data = (resp.get('data') or {}).get('data')
    if not isinstance(data, dict):
        raise ElevateError(f'{path} is not a KV v2 secret')
    missing = [k for k in REQUIRED if not (isinstance(data.get(k), str) and data[k].strip())]
    if missing:
        raise ElevateError(f'{path} has no {", ".join(missing)}')
    return data


def _kv_mount(addr, headers, path):
    """The KV v2 mount holding PATH ("secret/"), asked the way the bao and vault CLIs ask it."""
    status, resp = bao_elevate.http_json('GET', f'{addr}/v1/sys/internal/ui/mounts/{path}', headers, timeout=30)
    if status != 200:
        raise ElevateError(f'reading {path} failed ({status}): {bao_elevate.error_text(resp)}')
    info = resp.get('data') or {}
    mount = info.get('path') or ''
    if (info.get('options') or {}).get('version') != '2' or not mount or not path.startswith(mount):
        raise ElevateError(f'{path} is not a KV v2 secret')
    return mount


def _write_private(path, text):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as f:
        f.write(text if text.endswith('\n') else text + '\n')


def _scrub(directory):
    """Overwrite then remove every file; best effort, never raises."""
    for name in os.listdir(directory):
        path = os.path.join(directory, name)
        try:
            size = os.path.getsize(path)
            with open(path, 'r+b') as f:
                f.write(b'\0' * size)
                f.flush()
                os.fsync(f.fileno())
        except OSError:
            pass
        try:
            os.unlink(path)
        except OSError:
            pass
    try:
        os.rmdir(directory)
    except OSError:
        pass


def _temp_base():
    runtime = os.environ.get('XDG_RUNTIME_DIR', '')
    if runtime and os.path.isdir(runtime) and os.access(runtime, os.W_OK | os.X_OK):
        return runtime
    return None


def ssh_command(directory, host, command, has_config):
    cmd = ['ssh']
    # A stored config resolves the alias; otherwise the user's own ~/.ssh/config does.
    if has_config:
        cmd += ['-F', os.path.join(directory, 'config')]
    cmd += ['-i', os.path.join(directory, 'id_ed25519'),
            '-o', 'IdentitiesOnly=yes',
            '-o', f'UserKnownHostsFile={os.path.join(directory, "known_hosts")}',
            '-o', 'GlobalKnownHostsFile=/dev/null',
            '-o', 'StrictHostKeyChecking=yes',
            '-o', 'BatchMode=yes',
            # No connection may outlive the key files, and nothing is forwarded.
            '-o', 'ControlMaster=no', '-o', 'ControlPath=none',
            '-o', 'ForwardAgent=no', '-o', 'ForwardX11=no', '-o', 'ClearAllForwardings=yes']
    if not command:
        cmd.append('-t')
    cmd += ['--', host, *command]
    return cmd


def run_ssh(data, host, command):
    """Run ssh with the key in a private directory; returns ssh's exit code."""
    directory = tempfile.mkdtemp(prefix='devbox-ssh-', dir=_temp_base())
    child = None

    def stop(signum, frame):
        if child and child.poll() is None:
            child.terminate()
        raise SystemExit(128 + signum)

    previous = {s: signal.signal(s, stop) for s in (signal.SIGTERM, signal.SIGHUP)}
    try:
        os.chmod(directory, 0o700)
        for name in ('id_ed25519', 'known_hosts', 'config'):
            if data.get(name):
                _write_private(os.path.join(directory, name), data[name])
        env = {k: v for k, v in os.environ.items() if k not in ('BAO_TOKEN', 'VAULT_TOKEN')}
        child = subprocess.Popen(ssh_command(directory, host, command, bool(data.get('config'))), env=env)
        while True:
            try:
                return child.wait()
            except KeyboardInterrupt:
                continue  # ssh got the same SIGINT from the terminal; wait for it to exit
    except FileNotFoundError:
        raise ElevateError('ssh is not installed')
    finally:
        _scrub(directory)
        for s, h in previous.items():
            signal.signal(s, h)


def run(session, host, command, path_arg, reason, ttl, out, total):
    path = kv_path(path_arg)
    if reason:
        file, granted = bao_elevate.run_elevate(session, reason, [path], ttl, out, total=total)
        print(f'elevated token valid for {granted or "the approved TTL"}, saved to {file} (mode 0600)', file=out)
    data = read_key(read_token(session), path)
    return run_ssh(data, host, command)
