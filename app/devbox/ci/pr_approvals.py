"""A PM's OK on a child's PR at one head commit, which the `merge-on-pm-ok` policy waits for.

Kept in its own file, not in the watcher's pr-events.json: a watcher pass rewrites that file whole at its end, which
would drop an OK given while the pass ran. Only the gateway writes it."""
import json
from pathlib import Path

from devbox.store import devbox_store as store


def _path():
    return Path(store.state_dir()) / "pr-approvals.json"


def _load():
    try:
        data = json.loads(_path().read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(records):
    store._atomic_write(str(_path()), json.dumps(records))


def get(ref):
    """The OK on PR REF ("owner/repo#N", in any case), or None."""
    return _load().get(ref.lower())


def put(record, child_alive):
    """Keep RECORD as its PR's only OK, dropping those of children that CHILD_ALIVE says have ended."""
    records = {key: kept for key, kept in _load().items() if child_alive(kept)}
    records[record["ref"].lower()] = record
    _save(records)


def remove(ref):
    records = _load()
    if records.pop(ref.lower(), None) is not None:
        _save(records)
