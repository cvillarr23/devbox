"""Drive a native session host over SSH exactly as the gateway does: bootstrap, rpc, forward.

CI runs it on a macos-latest runner against its own sshd (docs/mac-target.md). It installs the
helper and the agent hooks into the target user's home, so point it at a disposable account.

    python tests/mac_target_smoke.py --host localhost --path /opt/homebrew/bin
"""
import argparse
import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import bootstrap  # noqa: E402
import environments  # noqa: E402

NAME = 'mac-smoke'
# argv[0] must read `claude` for process discovery, as a real install's does.
FAKE_CLAUDE = '#!/bin/bash\nexec -a claude sleep 600\n'


class Helper:
    def __init__(self, config):
        self.proc = subprocess.Popen(environments.transport(config, environments.helper_command(config, 'rpc')),
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def __call__(self, operation, **request):
        self.proc.stdin.write(json.dumps({'operation': operation, **request}) + '\n')
        self.proc.stdin.flush()
        reply = json.loads(self.proc.stdout.readline())
        if isinstance(reply, dict) and 'error' in reply:
            raise RuntimeError(f'{operation}: {reply["error"]}')
        return reply

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=10)


def until(what, check, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(0.5)
    raise SystemExit(f'timed out waiting for {what}')


def live(config):
    out = subprocess.run(environments.transport(config, environments.with_path(
        config, ['zellij', 'list-sessions', '-s', '-n'])), capture_output=True, text=True).stdout
    return NAME in out.split()


PROBE = """
import os, subprocess, sys
sys.path.insert(0, os.path.expanduser('~/.local/share/devbox'))
import proc_info as P
print(subprocess.run(['zellij', 'list-sessions', '-n'], capture_output=True, text=True).stdout)
print(subprocess.run(['ps', '-axo', 'pid,ppid,stat,command'], capture_output=True, text=True).stdout)
for pid in P.pids():
    try:
        args = P.argv(pid)
    except Exception as exc:
        continue
    if args and ('claude' in args[0] or 'zellij' in args[0]):
        try:
            env = {k: v for k, v in P.environ(pid).items() if k.startswith(('ZELLIJ', 'DEVBOX'))}
            print(pid, P.parent(pid), args, P.cwd(pid), env)
        except Exception as exc:
            print(pid, args, 'error:', repr(exc))
"""


def diagnose(config, helper):
    """What the target sees when discovery fails: the snapshot, Zellij's sessions and the process table."""
    print('snapshot:', helper('snapshot', sessions=[NAME], responses={}))
    out = subprocess.run(environments.transport(config, environments.with_path(config, ['python3', '-c', PROBE])),
                         capture_output=True, text=True)
    print(out.stdout, out.stderr)


def echo_server():
    server = socket.create_server(('127.0.0.1', 0))

    def serve():
        conn, _ = server.accept()
        with conn:
            while data := conn.recv(65536):
                conn.sendall(data)
    threading.Thread(target=serve, daemon=True).start()
    return server.getsockname()[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--host', default='localhost')
    parser.add_argument('--path', action='append', default=[], help='directory ahead of PATH on the target')
    args = parser.parse_args()

    work = Path(tempfile.mkdtemp(prefix='devbox-mac-smoke-')).resolve()
    fake_bin = work / 'bin'
    fake_bin.mkdir()
    (fake_bin / 'claude').write_text(FAKE_CLAUDE)
    (fake_bin / 'claude').chmod(0o755)
    repo = work / 'repo'
    repo.mkdir()
    config = {'type': 'ssh', 'host': args.host, 'path': [str(fake_bin), *args.path]}

    print(asyncio.run(bootstrap.bootstrap(config)).strip())
    helper = Helper(config)
    try:
        hello = helper('hello')
        assert hello['bundle'] == bootstrap.bundle_hash(), hello
        report = helper('doctor')
        print('target:', report['platform'], 'zellij', report['tools']['zellij'].get('version'))

        cwd = helper('check', cwd=str(repo))['cwd']
        helper('spawn', session=NAME, cwd=cwd, prompt='smoke',
               spec={'agent': 'claude', 'model': '', 'permission_mode': '', 'effort': ''})

        def agent():
            states = helper('snapshot', sessions=[NAME], responses={})['states']
            return next((a for a in states[NAME]['agents'] if a.get('agent') == 'claude'), None)
        try:
            found = until('the spawned agent in a snapshot', agent)
        except SystemExit:
            diagnose(config, helper)
            raise
        assert found['pane'] == '0' and os.path.realpath(found['cwd']) == str(repo), found
        print('agent discovered:', {k: found[k] for k in ('pid', 'pane', 'cwd', 'state')})

        helper('kill', session=NAME)
        until('the session to stop', lambda: not live(config))
        helper('ensure-session', session=NAME, cwd=cwd)
        until('the restored session', lambda: live(config))
        print('session restored without a client')

        port = echo_server()
        forwarded = subprocess.run(environments.transport(config, environments.helper_command(config, 'forward', str(port))),
                                   input=b'ping\n', capture_output=True, timeout=30)
        assert forwarded.stdout == b'ping\n', forwarded
        print('forward round-trips')
    finally:
        try:
            helper('kill', session=NAME)
        finally:
            helper.close()
    print('mac target smoke: ok')


if __name__ == '__main__':
    main()
