"""Who messaged whom, for the graph's Messages chip: <state>/message_edges.json, one row per ordered pair of
session uids with a count and the time of the last send. Never text, kinds or names: message text stays in the
inboxes. Only the gateway writes it, from its one event loop, and record() never awaits, so two sends can't lose a
count."""
import json
import os
import time

from devbox.store import devbox_store as store

FILE = "message_edges.json"
FIELDS = ("from_uid", "to_uid", "count", "last_at")


def _path():
    return os.path.join(store.state_dir(), FILE)


def _rows():
    """{(from_uid, to_uid): row}; empty when the file is missing or damaged."""
    try:
        raw = store._read(_path())
        return {(r["from_uid"], r["to_uid"]): r for r in map(_row, json.loads(raw) if raw else [])}
    except (ValueError, TypeError, KeyError):
        return {}


def _row(found):
    """FOUND with exactly FIELDS, its numbers checked so a damaged row can't fail a later count."""
    row = {k: found[k] for k in FIELDS}
    if not (isinstance(row["count"], int) and isinstance(row["last_at"], (int, float))):
        raise ValueError("damaged message edge")
    return row


def _between(rows, uids):
    return [row for (a, b), row in rows.items() if a in uids and b in uids]


def record(from_uid, to_uid, live):
    """Count one message from FROM_UID to TO_UID. LIVE returns the uids of the running sessions; it is asked
    only when the pair is new, to drop the pairs of ended sessions so the file stays bounded."""
    rows = _rows()
    pair = (from_uid, to_uid)
    if pair not in rows:
        keep = set(live()) | {from_uid, to_uid}
        rows = {(r["from_uid"], r["to_uid"]): r for r in _between(rows, keep)}
    row = rows.setdefault(pair, {"from_uid": from_uid, "to_uid": to_uid, "count": 0, "last_at": 0})
    row["count"] += 1
    row["last_at"] = time.time()
    os.makedirs(store.state_dir(), exist_ok=True)
    store._atomic_write(_path(), json.dumps(list(rows.values()), separators=(",", ":")) + "\n")


def edges(live_uids):
    """The rows whose two ends are both in LIVE_UIDS."""
    return _between(_rows(), live_uids)
