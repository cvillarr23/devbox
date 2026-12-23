"""Sessions whose agent, or a command it started, sits in an uninterruptible kernel wait.

Such a process ignores signals and produces no hook event, so the session would read "working"
for good. The tracker looks at the process table, only while some agent is working, and reports
a blocker once it has stayed blocked for `DEVBOX_STUCK_AFTER` seconds. It never signals anything.
"""
import os
import subprocess

from devbox.agents import proc_info
from devbox.gateway import redact

SAMPLE_EVERY = 15      # seconds between two process-table samples
DEFAULT_AFTER = 600    # seconds a blocker must stay blocked before it counts
COMMAND_CAP = 200
BLOCKED = ('D', 'U')


def stuck_after():
    try:
        return float(os.environ.get('DEVBOX_STUCK_AFTER', DEFAULT_AFTER))
    except ValueError:
        return DEFAULT_AFTER


def _descendants(root, children):
    """ROOT and every process below it."""
    found, todo = [], [root]
    while todo:
        pid = todo.pop()
        found.append(pid)
        todo.extend(children.get(pid, ()))
    return found


def _children(table):
    children = {}
    for pid, (ppid, _) in table.items():
        children.setdefault(ppid, []).append(pid)
    return children


def _command(pid):
    try:
        text = ' '.join(proc_info.argv(pid))
    except OSError:
        text = ''
    return redact.redact(text)[:COMMAND_CAP]


class Tracker:
    def __init__(self):
        self._sampled = None   # time of the last process-table sample
        self._seen = {}        # (pid, start identity) -> {since, state} for processes seen blocked
        self.stuck = {}        # name -> {since, pid, state, command} as of the last sample

    def update(self, agents, now):
        """{name: record} for sessions with a stuck blocker. AGENTS is {name: [agent records]} of local
        sessions; only the working ones are looked at, and no more than once per SAMPLE_EVERY."""
        working = {n: [a for a in recs if a.get('state') == 'working' and a.get('pid')] for n, recs in agents.items()}
        working = {n: recs for n, recs in working.items() if recs}
        if not working:
            self._seen, self.stuck, self._sampled = {}, {}, None
            return self.stuck
        if self._sampled is not None and now - self._sampled < SAMPLE_EVERY:
            return self.stuck
        self._sampled = now
        try:
            table = proc_info.table()
        except (OSError, ValueError, subprocess.SubprocessError):
            return self.stuck  # keep what we knew; try again next time
        self.stuck = self._scan(working, table, now)
        return self.stuck

    def _scan(self, working, table, now):
        children = _children(table)
        seen, stuck = {}, {}
        for name, recs in working.items():
            for rec in recs:
                for pid in _descendants(rec['pid'], children):
                    state = table.get(pid, (0, ''))[1]
                    if state not in BLOCKED:
                        continue
                    since = self._seen.get(pid, {}).get('since', now)
                    seen[pid] = {'since': since, 'state': state}
                    if now - since >= stuck_after() and (name not in stuck or since < stuck[name]['since']):
                        stuck[name] = {'since': since, 'pid': pid, 'state': state, 'command': _command(pid)}
        self._seen = seen
        return stuck
