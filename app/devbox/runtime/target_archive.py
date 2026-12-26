"""Ended remote sessions whose folder on the target is still to be archived (gateway only).

A kill adds its session here before it asks the target, so a target that is unreachable, a helper too old to
know the `archive` operation or a gateway restart only delays the move: a session that connects to the same
target later has what is due sent. Each entry is {name, uid, target}, TARGET being the one recorded on the session;
the helper moves a folder only while it still has that uid and the Zellij session is gone.
"""
import json
import os

from devbox.store import devbox_store as store

MAX_PENDING = 500  # the newest are kept, so targets that never come back cannot grow the list


def path():
    return os.path.join(store.state_dir(), 'target-archive.json')


def add(name, uid, target):
    """Add an ended session; returns its entry."""
    entry = {'name': name, 'uid': uid, 'target': target}
    _save([*_load(), entry][-MAX_PENDING:])
    return entry


def due(config, same_target):
    """The entries for the host or cluster CONFIG names, as SAME_TARGET(recorded, configured) judges it."""
    return [e for e in _load() if same_target(e['target'], config)]


def settle(entries, failed):
    """Forget ENTRIES, which the target has answered for, except those whose uid is in FAILED."""
    done = {e['uid'] for e in entries} - set(failed)
    _save([e for e in _load() if e['uid'] not in done])


def _load():
    try:
        found = json.loads(store._read(path()) or '[]')
    except (OSError, ValueError) as exc:
        print('Could not read the folders to archive on targets: %s' % exc, flush=True)
        return []
    return [e for e in found if _is_entry(e)] if isinstance(found, list) else []


def _is_entry(entry):
    return (isinstance(entry, dict) and isinstance(entry.get('name'), str) and isinstance(entry.get('uid'), str)
            and isinstance(entry.get('target'), dict))


def _save(entries):
    store._atomic_write(path(), json.dumps(entries, indent=2) + '\n')
