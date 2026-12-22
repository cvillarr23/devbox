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


def _write_state(name, **changes):
    store._atomic_write(_state_path(name), json.dumps({**_read_state(name), **changes}) + "\n")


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


def _closed_by_user(item, pane):
    by = item.get("updated_by") or {}
    return str(by.get("pane") or "") != str(pane or "")


def needs_notice(name, pane):
    """One line per item of NAME's that someone else closed since the last notice, or None. The
    cursor moves past everything seen, so each close is shown once."""
    if not _setting("needs_notice", True):
        return None
    now = time.time()
    cursor = _read_state(name).get("needs_seen")
    if not isinstance(cursor, (int, float)):
        _write_state(name, needs_seen=now)  # first look: earlier closes are history
        return None
    closed = [i for i in widgets.read(name, "needs")["items"]
              if i.get("state") in ("done", "dismissed") and (i.get("done_at") or 0) > cursor]
    if not closed:
        return None
    _write_state(name, needs_seen=max(i["done_at"] for i in closed))
    closed = [i for i in closed if _closed_by_user(i, pane)]
    if not closed:
        return None
    closed.sort(key=lambda i: i["done_at"])
    lines = ["%s %s: %s" % (i["id"], i["state"], _clip(i.get("text"), ITEM_MAX)) for i in closed[:MAX_CLOSED]]
    if len(closed) > MAX_CLOSED:
        lines.append("+%d more" % (len(closed) - MAX_CLOSED))
    return _clip_block(["[devbox state] Needs-me items closed since your last turn: " + "; ".join(lines)], NOTICE_BUDGET)


def journal_reminder(name, now=None):
    """A one-line reminder when the journal has been quiet for `journal_after` seconds, once per
    quiet stretch; None when off (the default) or not due."""
    if not _setting("journal_reminder", False):
        return None
    now = time.time() if now is None else now
    last = max([e.get("at") or 0 for e in widgets.read(name, "journal", limit=1)["items"]]
               + [_read_state(name).get("reminded") or 0])
    if not last:
        _write_state(name, reminded=now)  # nothing to measure from yet: start the clock
        return None
    after = _setting("journal_after", JOURNAL_AFTER)
    if now - last < after:
        return None
    _write_state(name, reminded=now)
    return ("[devbox state] No journal entry for %d min. If you decided, fixed or opened something worth "
            "keeping, run devbox journal add; otherwise carry on." % ((now - last) // 60))
