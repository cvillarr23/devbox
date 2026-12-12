"""devbox ssh-elevated against a fake `bao` and a fake `ssh`; the elevation flow itself is covered
in test_bao_elevate.py, so only the `--reason` hand-off is exercised here (through its fakes)."""
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from test_bao_elevate import BASELINE, ELEVATED, Fake

CLI = str(Path(__file__).resolve().parents[1] / 'cli.py')
KEY = '-----BEGIN OPENSSH PRIVATE KEY-----\nfake\n-----END OPENSSH PRIVATE KEY-----'
SECRET = {'id_ed25519': KEY, 'known_hosts': 'host ssh-ed25519 AAAA',
          'config': 'Host box-admin\n  HostName 192.0.2.1\n  User admin\n'}

# The fake ssh records its argv, env and the key directory's listing and modes, then exits $SSH_EXIT.
FAKE_SSH = r'''#!/usr/bin/env python3
import json, os, stat, sys
args = sys.argv[1:]
keydir = os.path.dirname(args[args.index('-i') + 1])
files = {n: oct(stat.S_IMODE(os.stat(os.path.join(keydir, n)).st_mode)) for n in os.listdir(keydir)}
key = open(os.path.join(keydir, 'id_ed25519')).read()
json.dump({'args': args, 'env': dict(os.environ), 'keydir': keydir,
           'dirmode': oct(stat.S_IMODE(os.stat(keydir).st_mode)), 'files': files, 'key': key},
          open(os.environ['SSH_RECORD'], 'w'))
sys.exit(int(os.environ.get('SSH_EXIT', '0')))
'''

# The fake bao answers `login` with the baseline and `kv get` with $KV_JSON, if the token is the elevated one.
FAKE_BAO = r'''#!/bin/sh
echo "$@" >> "$BAO_LOG"
case "$1" in
  login) printf '%s\n' "''' + BASELINE + r'''" ;;
  kv)
    [ "$BAO_TOKEN" = "''' + ELEVATED + r'''" ] || { echo "permission denied" >&2; exit 2; }
    [ -n "$KV_JSON" ] || { echo "No value found" >&2; exit 2; }
    printf '%s' "$KV_JSON" ;;
esac
'''


@pytest.fixture
def env(tmp_path):
    fake = Fake()
    bindir = tmp_path / 'bin'
    bindir.mkdir()
    for name, body in (('bao', FAKE_BAO), ('ssh', FAKE_SSH)):
        (bindir / name).write_text(body)
        (bindir / name).chmod(0o755)
    jwt = tmp_path / 'jwt'
    jwt.write_text('sa-jwt')
    home = tmp_path / 'home'
    home.mkdir()
    runtime = tmp_path / 'run'
    runtime.mkdir(mode=0o700)
    e = {'PATH': f'{bindir}:{os.environ["PATH"]}', 'HOME': str(home), 'DEVBOX_STATE_DIR': str(tmp_path / 'state'),
         'ZELLIJ_SESSION_NAME': 's1', 'DEVBOX_BAO_BROKER_URL': fake.url, 'BAO_ADDR': fake.url,
         'DEVBOX_BAO_K8S_ROLE': 'devbox', 'DEVBOX_BAO_JWT_FILE': str(jwt), 'XDG_RUNTIME_DIR': str(runtime),
         'DEVBOX_SSH_ELEVATED_PATH': 'secret/admin/ssh', 'KV_JSON': json.dumps({'data': {'data': SECRET}}),
         'BAO_LOG': str(tmp_path / 'bao-log'), 'SSH_RECORD': str(tmp_path / 'ssh.json')}
    yield e, fake, tmp_path
    fake.shutdown()


def run(env, *args):
    return subprocess.run([sys.executable, CLI, 'devbox', 'ssh-elevated', *args], env=env,
                          capture_output=True, text=True, timeout=30)


def elevate(tmp):
    f = tmp / 'state' / 'sessions' / 's1' / 'bao-token'
    f.parent.mkdir(parents=True)
    f.write_text(ELEVATED)


def record(tmp):
    return json.loads((tmp / 'ssh.json').read_text())


def test_unconfigured_explains_itself(env):
    e, fake, tmp = env
    del e['DEVBOX_SSH_ELEVATED_PATH']
    elevate(tmp)
    r = run(e, 'box-admin', '--', 'true')
    assert r.returncode == 1 and 'not configured' in r.stderr and 'DEVBOX_SSH_ELEVATED_PATH' in r.stderr
    assert not (tmp / 'ssh.json').exists()


def test_no_token_without_reason(env):
    e, fake, tmp = env
    r = run(e, 'box-admin', '--', 'true')
    assert r.returncode == 1 and 'no elevated token' in r.stderr and '--reason' in r.stderr
    assert fake.calls == [] and not (tmp / 'ssh.json').exists()


def test_runs_ssh_with_private_files_then_removes_them(env):
    e, fake, tmp = env
    elevate(tmp)
    r = run(e, 'box-admin', '--', 'sudo', '-n', 'true')
    assert r.returncode == 0, r.stderr
    rec = record(tmp)
    keydir = rec['keydir']
    assert keydir.startswith(e['XDG_RUNTIME_DIR'])
    assert rec['dirmode'] == '0o700'
    assert rec['files'] == {'id_ed25519': '0o600', 'known_hosts': '0o600', 'config': '0o600'}
    assert rec['key'] == KEY + '\n'
    args = rec['args']
    assert args[args.index('-F') + 1] == os.path.join(keydir, 'config')
    for opt in ('IdentitiesOnly=yes', 'StrictHostKeyChecking=yes', 'BatchMode=yes', 'ControlPath=none',
                f'UserKnownHostsFile={keydir}/known_hosts'):
        assert opt in args
    assert args[-5:] == ['--', 'box-admin', 'sudo', '-n', 'true'] and '-t' not in args
    assert 'BAO_TOKEN' not in rec['env'] and 'VAULT_TOKEN' not in rec['env']
    assert not os.path.exists(keydir)
    assert 'kv get -format=json secret/admin/ssh' in (tmp / 'bao-log').read_text()
    assert ELEVATED not in r.stdout + r.stderr and KEY not in r.stdout + r.stderr


def test_exit_code_passes_through_and_files_are_removed(env):
    e, fake, tmp = env
    elevate(tmp)
    e['SSH_EXIT'] = '7'
    r = run(e, 'box-admin', '--', 'false')
    assert r.returncode == 7
    assert not os.path.exists(record(tmp)['keydir'])


def test_no_command_asks_for_a_tty_and_no_config_uses_users_own(env):
    e, fake, tmp = env
    elevate(tmp)
    e['KV_JSON'] = json.dumps({'data': {'data': {k: SECRET[k] for k in ('id_ed25519', 'known_hosts')}}})
    r = run(e, 'admin@192.0.2.1')
    assert r.returncode == 0, r.stderr
    args = record(tmp)['args']
    assert '-t' in args and '-F' not in args and args[-2:] == ['--', 'admin@192.0.2.1']


def test_path_flag_overrides_env(env):
    e, fake, tmp = env
    elevate(tmp)
    r = run(e, '--path', 'secret/other/ssh/', 'box-admin', '--', 'true')
    assert r.returncode == 0, r.stderr
    assert 'kv get -format=json secret/other/ssh' in (tmp / 'bao-log').read_text()


def test_missing_fields_and_denied_reads_fail_before_ssh(env):
    e, fake, tmp = env
    elevate(tmp)
    e['KV_JSON'] = json.dumps({'data': {'data': {'id_ed25519': KEY}}})
    r = run(e, 'box-admin', '--', 'true')
    assert r.returncode == 1 and 'no known_hosts' in r.stderr
    (tmp / 'state' / 'sessions' / 's1' / 'bao-token').write_text('hvs.WRONG')
    r = run(e, 'box-admin', '--', 'true')
    assert r.returncode == 1 and 'permission denied' in r.stderr
    assert not (tmp / 'ssh.json').exists()
    assert os.listdir(e['XDG_RUNTIME_DIR']) == []


def test_reason_elevates_with_the_path_then_runs(env):
    e, fake, tmp = env
    r = run(e, '--reason', 'restart docker', '--ttl', '1h', 'box-admin', '--', 'true')
    assert r.returncode == 0, r.stderr
    body = [c for c in fake.calls if c[1] == '/v1/requests'][0][3]
    assert body == {'reason': 'restart docker', 'paths': ['secret/admin/ssh'], 'ttl': '1h'}
    assert record(tmp)['args'][-3:] == ['--', 'box-admin', 'true']
    f = tmp / 'state' / 'sessions' / 's1' / 'bao-token'
    assert stat.S_IMODE(f.stat().st_mode) == 0o600


def test_unwritable_runtime_dir_falls_back_to_tmp(env):
    e, fake, tmp = env
    elevate(tmp)
    e['XDG_RUNTIME_DIR'] = str(tmp / 'missing')
    r = run(e, 'box-admin', '--', 'true')
    assert r.returncode == 0, r.stderr
    assert not record(tmp)['keydir'].startswith(str(tmp / 'missing'))
