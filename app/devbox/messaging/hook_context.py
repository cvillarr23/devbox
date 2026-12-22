"""What `devbox-status hook` injects about a session's structured state, with no agent tool call.

SessionStart: the hand-off status and open Needs-me items. UserPromptSubmit: a line for each of the
agent's Needs-me items the user closed since the last notice. Stop (off by default): a reminder to
journal after a long quiet stretch. Each text has a size budget, so it stays cheap; all of it reads
the local store only. Settings are the `[hooks]` section of the user config.
"""
import json
import os
import time

from devbox.messaging import journal, widgets
from devbox.store import devbox_store as store, user_config

START_BUDGET = 1200
NOTICE_BUDGET = 400
MAX_NEEDS = 5
MAX_CLOSED = 3
FIELD_MAX = 200
ITEM_MAX = 100
JOURNAL_AFTER = 2700


def _setting(key, default):
    value = user_config.section("hooks").get(key)
    return value if isinstance(value, type(default)) else default


def _clip(text, limit):
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _state_path(name):
    return os.path.join(store.session_dir(name), "hook_state.json")


def _read_state(name):
    try:
        state = json.loads(store._read(_state_path(name)) or "{}")
    except ValueError:
        return {}
    return state if isinstance(state, dict) else {}


def _update_state(name, change):
    """Merge CHANGE(state) into the state file under the session lock, so hooks from two panes
    can't overwrite each other's cursors. CHANGE must not read widgets (they take the same lock)."""
    with store._locked(name):
        state = _read_state(name)
        result = change(state)
        store._atomic_write(_state_path(name), json.dumps(state) + "\n")
    return result


def _open_needs(name):
    return [i for i in widgets.read(name, "needs")["items"] if i.get("state") == "open"]


def _status_lines(name):
    status = journal.status_item(widgets.read(name, "status")["items"]) or {}
    return ["%s: %s" % (k.capitalize(), _clip(status[k], FIELD_MAX)) for k in journal.STATUS_FIELDS
            if (status.get(k) or "").strip()]


def _needs_lines(found):
    lines = ["- %s [%s] %s" % (i["id"], i.get("kind", "do"), _clip(i.get("text"), ITEM_MAX)) for i in found[:MAX_NEEDS]]
    if len(found) > MAX_NEEDS:
        lines.append("- +%d more (devbox needs list)" % (len(found) - MAX_NEEDS))
    return lines


def session_start(name):
    """The status block and open Needs-me items, or None when there is nothing to show."""
    if not _setting("session_state", True):
        return None
    status, found = _status_lines(name), _open_needs(name)
    if not status and not found:
        return None
    lines = ["[devbox state] Hand-off from earlier in this session (devbox handoff show for more):"] + status
    if found:
        lines += ["Open Needs-me items you added:"] + _needs_lines(found)
    return _clip_block(lines, START_BUDGET)


def _clip_block(lines, budget):
    text = "\n".join(lines)
    return text if len(text) <= budget else text[:budget - 1].rstrip() + "…"


def _closed_by_other(item, name):
    """Someone other than the session itself closed ITEM: the user, or an ancestor."""
    return (item.get("updated_by") or {}).get("session") != name


def needs_notice(name):
    """One line per item of NAME's that someone else closed since the last notice, or None. The
    cursor moves past everything seen, so each close is shown once."""
    if not _setting("needs_notice", True):
        return None
    now = time.time()
    items = widgets.read(name, "needs")["items"]

    def advance(state):
        cursor = state.get("needs_seen")
        if not isinstance(cursor, (int, float)):
            state["needs_seen"] = now  # first look: earlier closes are history
            return []
        closed = [i for i in items if i.get("state") in ("done", "dismissed") and (i.get("done_at") or 0) > cursor]
        if closed:
            state["needs_seen"] = max(i["done_at"] for i in closed)
        return sorted(closed, key=lambda i: i["done_at"])

    closed = [i for i in _update_state(name, advance) if _closed_by_other(i, name)]
    if not closed:
        return None
    lines = ["%s %s: %s" % (i["id"], i["state"], _clip(i.get("text"), ITEM_MAX)) for i in closed[:MAX_CLOSED]]
    if len(closed) > MAX_CLOSED:
        lines.append("+%d more" % (len(closed) - MAX_CLOSED))
    return _clip_block(["[devbox state] Needs-me items closed since your last turn: " + "; ".join(lines)], NOTICE_BUDGET)


def start_cursor(name, now=None):
    """Set the closed-item cursor at session start (once), so a tick before the first prompt is seen."""
    now = time.time() if now is None else now
    _update_state(name, lambda state: state.setdefault("needs_seen", now))


def start_clock(name, now=None):
    """Start the quiet-journal timer for a session that has no entry yet (once), so a long first
    turn is measured from its start."""
    if _setting("journal_reminder", False):
        now = time.time() if now is None else now
        _update_state(name, lambda state: state.setdefault("clock", now))


def journal_reminder(name, now=None):
    """A one-line reminder when the journal has been quiet for `journal_after` seconds, once per
    newest entry (silent until a new one is written); None when off (the default) or not due."""
    if not _setting("journal_reminder", False):
        return None
    now = time.time() if now is None else now
    entries = widgets.read(name, "journal", limit=1)["items"]
    newest = max([e.get("at") or 0 for e in entries], default=0)

    def due(state):
        last = newest or state.setdefault("clock", now)
        if now - last < _setting("journal_after", JOURNAL_AFTER) or state.get("reminded_for") == last:
            return None
        state["reminded_for"] = last
        return last

    last = _update_state(name, due)
    if last is None:
        return None
    return ("[devbox state] No journal entry for %d min. If you decided, fixed or opened something worth "
            "keeping, run devbox journal add; otherwise carry on." % ((now - last) // 60))
