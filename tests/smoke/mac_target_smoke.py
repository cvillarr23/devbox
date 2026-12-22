"""Drive a native session host over SSH exactly as the gateway does: bootstrap, rpc, forward.

CI runs it on a macos-latest runner against its own sshd (docs/install/mac-target.md). From a gateway,
point it at the Mac's ssh host. Its fake claude, repo and echo server live in a temp directory on
the target, and it creates and kills only its own `mac-smoke` session. It installs the helper and
the agent hooks into the target user's home, as `devbox env bootstrap` does.

    python tests/smoke/mac_target_smoke.py --host localhost --path /opt/homebrew/bin
"""
import argparse
import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'app'))
from devbox.install import bootstrap  # noqa: E402
from devbox.store import environments  # noqa: E402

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
from devbox.agents import proc_info as P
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


# Makes the scratch directory on the target and prints its physical path.
SCRATCH = 'd=$(mktemp -d /tmp/devbox-mac-smoke.XXXXXX) && mkdir "$d/bin" "$d/repo" && cd "$d" && pwd -P'
# Writes stdin to the fake claude in the scratch directory given as $1.
WRITE_CLAUDE = 'cat > "$1/bin/claude" && chmod 755 "$1/bin/claude"'
ECHO = """
import socket, sys
server = socket.create_server(('127.0.0.1', 0))
print(server.getsockname()[1], flush=True)
conn, _ = server.accept()
while data := conn.recv(65536):
    conn.sendall(data)
"""


def on_target(config, command, **kwargs):
    return subprocess.run(environments.transport(config, command), capture_output=True, check=True, **kwargs)


def scratch(config):
    """A temp directory on the target holding bin/claude (the fake agent) and repo/."""
    work = on_target(config, ['sh', '-c', SCRATCH], text=True).stdout.strip()
    on_target(config, ['sh', '-c', WRITE_CLAUDE, 'sh', work], input=FAKE_CLAUDE.encode())
    return work


def echo_server(config):
    """An echo server on the target's loopback, for one connection; returns (process, port)."""
    proc = subprocess.Popen(environments.transport(config, environments.with_path(config, ['python3', '-c', ECHO])),
                            stdout=subprocess.PIPE, text=True)
    return proc, int(proc.stdout.readline())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--host', default='localhost')
    parser.add_argument('--path', action='append', default=[], help='directory ahead of PATH on the target')
    args = parser.parse_args()

    config = {'type': 'ssh', 'host': args.host, 'path': args.path}
    work = scratch(config)
    repo = f'{work}/repo'
    config['path'] = [f'{work}/bin', *args.path]
    try:
        run(config, repo)
    finally:
        on_target(config, ['rm', '-rf', work])
    print('mac target smoke: ok')


def run(config, repo):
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
        assert found['pane'] == '0' and found['cwd'] == repo, found
        print('agent discovered:', {k: found[k] for k in ('pid', 'pane', 'cwd', 'state')})

        helper('kill', session=NAME)
        until('the session to stop', lambda: not live(config))
        helper('ensure-session', session=NAME, cwd=cwd)
        until('the restored session', lambda: live(config))
        print('session restored without a client')

        server, port = echo_server(config)
        try:
            forwarded = subprocess.run(environments.transport(config, environments.helper_command(config, 'forward', str(port))),
                                       input=b'ping\n', capture_output=True, timeout=30)
        finally:
            server.kill()
        assert forwarded.stdout == b'ping\n', forwarded
        print('forward round-trips')
    finally:
        try:
            helper('kill', session=NAME)
        finally:
            helper.close()


if __name__ == '__main__':
    main()
