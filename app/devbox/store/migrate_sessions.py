"""devbox migrate-sessions: repoint sessions in runtime.json at another environment.

Works on the state file directly, so it runs while the server is stopped (or
before it starts). Ports and working directories are kept, and every moved
session is marked for restore so the next start reattaches it, or recreates it
and resumes the conversation.
"""
import argparse
import asyncio
import json
import os
import socket
import sys
import time
from pathlib import Path

from devbox.store import devbox_store as store
from devbox.store import environments


def server_running():
    """True when a devbox server answers on its control socket."""
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(1)
    try:
        sock.connect(os.environ.get('DEVBOX_SOCKET', '/tmp/devbox-control.sock'))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def parser():
    p = argparse.ArgumentParser(prog='devbox migrate-sessions',
                                description='Point sessions at another environment, or back to local.')
    p.add_argument('--to', required=True, metavar='ENV|local', help='target environment name, or local to roll back')
    p.add_argument('--dry-run', action='store_true', help='print the plan and change nothing')
    p.add_argument('--force', action='store_true', help='proceed although the target environment is unreachable')
    p.add_argument('sessions', nargs='*', metavar='SESSION',
                   help='sessions to move (default: every session not already at the target)')
    return p


def plan(sessions, to, names):
    """Return (moves, skipped): sessions to rewrite and sessions already at the target."""
    unknown = [n for n in names if n not in sessions]
    if unknown:
        raise ValueError('Unknown session: ' + ', '.join(unknown))
    chosen = names or list(sessions)
    moves = [n for n in chosen if sessions[n].get('environment', 'local') != to]
    return moves, [n for n in chosen if n not in moves]


def backup(path):
    stamp = time.strftime('%Y%m%d-%H%M%S')
    copy = path.with_name(f'{path.name}.{stamp}.bak')
    n = 1
    while copy.exists():
        copy = path.with_name(f'{path.name}.{stamp}-{n}.bak')
        n += 1
    copy.write_bytes(path.read_bytes())
    return copy


def run(argv, out=sys.stdout):
    args = parser().parse_args(argv)
    targets = environments.load()
    if args.to not in targets:
        raise ValueError(f'Unknown environment {args.to!r}; known: ' + ', '.join(sorted(targets)))
    path = Path(store.state_dir()) / 'runtime.json'
    sessions = json.loads(path.read_text()) if path.exists() else {}
    moves, skipped = plan(sessions, args.to, args.sessions)

    if not args.dry_run and server_running():
        raise ValueError('devbox is running: stop devbox first (a running server would overwrite the change)')

    print(f'Migrate to {args.to}: {len(moves)} to move, {len(skipped)} already there', file=out)
    for name in moves:
        entry = sessions[name]
        print(f'  {name}: {entry.get("environment", "local")} -> {args.to} (port {entry["port"]}, cwd {entry["cwd"]}, '
              f'stored state {entry.get("connection", "unknown")})', file=out)
    for name in skipped:
        print(f'  {name}: already {args.to}, unchanged', file=out)

    target = {'type': 'local'}
    problems = []
    if moves and args.to != 'local':
        try:
            target = asyncio.run(environments.resolve(targets[args.to]))
        except Exception as exc:
            target = dict(targets[args.to])
            problems.append(f'environment {args.to} is unreachable: {exc}')
    for problem in problems:
        print(('Warning (--force): ' if args.force else 'Refusing: ') + problem, file=out)
    if problems and not args.force and not args.dry_run:
        raise ValueError('Nothing changed: ' + '; '.join(problems) + ' (--force overrides)')
    if args.dry_run:
        print('Dry run: nothing changed.', file=out)
        return
    if not moves:
        print('Nothing to do.', file=out)
        return

    saved = backup(path)
    for name in moves:
        entry = sessions[name]
        entry.update(environment=args.to, target=dict(target), connection='stopped', restore=True)
        entry.pop('restore_status', None)
        entry.pop('restore_pending', None)
    store._atomic_write(str(path), json.dumps(sessions, indent=2))
    print(f'Backed up runtime.json to {saved}. Moved {len(moves)} session(s); start devbox to restore them.', file=out)
