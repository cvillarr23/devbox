"""What `devbox-status hook` injects about a session's structured state, with no agent tool call.

SessionStart: the hand-off status and open Needs-me items. UserPromptSubmit: a line for each of the
agent's Needs-me items the user closed since the last notice. Stop (off by default): a reminder to
journal after a long quiet stretch. Each text has a size budget, so it stays cheap; all of it reads
the local store only. Settings are the `[hooks]` section of the user config.

A remote SSH or Kubernetes helper has neither the widgets nor the config, so the gateway mirrors
them there (`mirror_for`, sent by the `hook-state` operation and stored by `write_mirror`); the hooks
read that mirror when it exists. The helper runs Python 3.10, which can't parse the TOML config.
"""
import json
import os
import time

from devbox.widgets import journal, widgets
from devbox.agents import usage
from devbox.agents import agent_state
from devbox.store import devbox_store as store, settings_registry, user_config

START_BUDGET = 1200
NOTICE_BUDGET = 400
MAX_NEEDS = 5
MAX_CLOSED = 3
FIELD_MAX = 200
ITEM_MAX = 100
JOURNAL_AFTER = 2700


MIRROR_FILE = "hook_mirror.json"
SETTING_DEFAULTS = {"session_state": True, "needs_notice": True, "context_notice": True, "journal_reminder": False, "journal_after": JOURNAL_AFTER}


def _mirror_path(name):
    return os.path.join(store.session_dir(name), MIRROR_FILE)


def _mirror(name):
    """The gateway's mirror of NAME's hook state on a remote target, or None for a local session."""
    try:
        found = json.loads(store._read(_mirror_path(name)) or "null")
    except ValueError:
        return None
    return found if isinstance(found, dict) else None


def drop_mirror(name):
    """Forget NAME's mirror (helper side, when the session is killed)."""
    try:
        os.remove(_mirror_path(name))
    except OSError:
        pass


def _now(name):
    """The time in the gateway's clock when NAME is mirrored (the mirror's item times are the gateway's,
    and the helper's clock may differ), else this machine's."""
    mirror = _mirror(name)
    return time.time() + (mirror.get("offset") or 0) if mirror else time.time()


def write_mirror(name, mirror):
    """Store the gateway's MIRROR for NAME's hooks (helper side), with this clock's offset from the
    gateway's, taken from the mirror's `now`."""
    gateway_now = mirror.get("now")
    mirror = {**{k: v for k, v in mirror.items() if k != "now"}, "offset": gateway_now - time.time() if gateway_now else 0}
    os.makedirs(store.session_dir(name), exist_ok=True)
    with store._locked(name):
        state = _read_state(name)
        if state.get("uid", mirror.get("uid")) != mirror.get("uid"):
            # A session recreated under this name: its cursors belong to the one before.
            store._atomic_write(_state_path(name), json.dumps({"uid": mirror.get("uid")}) + "\n")
        elif "uid" not in state:
            # Cursors taken before the first mirror landed are in this helper's clock: move them to the gateway's.
            for key in ("needs_seen", "clock"):
                if isinstance(state.get(key), (int, float)):
                    state[key] += mirror["offset"]
            state["uid"] = mirror.get("uid")
            store._atomic_write(_state_path(name), json.dumps(state) + "\n")
        store._atomic_write(_mirror_path(name), json.dumps(mirror, sort_keys=True) + "\n")


def _valid(value, default):
    return isinstance(value, type(default)) and isinstance(value, bool) == isinstance(default, bool)


def _setting(name, key, default):
    mirror = _mirror(name)
    value = (mirror.get("settings") or {} if mirror else user_config.section("hooks")).get(key)
    return value if _valid(value, default) else default


def mirror_for(name):
    """Read-only, so it can't recreate a session killed meanwhile; the caller allocates the uid first.
    What a remote helper needs to inject NAME's state (gateway side): the resolved hook settings,
    the status block, the Needs-me items (open, plus those closed by someone else, which are all a notice reports) and the newest journal time."""
    if not os.path.isdir(store.session_dir(name)):  # killed meanwhile: widget reads would recreate it
        return None
    items = widgets.read(name, "needs")["items"]
    closed = [i for i in items if i.get("state") in ("done", "dismissed") and _closed_by_other(i, name)]
    entries = widgets.read(name, "journal", limit=1)["items"]
    status = journal.status_item(widgets.read(name, "status")["items"]) or {}
    return {
        "uid": store.read_meta(name).get("uid") or "",
        "model": (agent_state.read_resume(name) or {}).get("model") or "",
        "is_pm": bool(store.children(name)),
        "settings": {**{k: _setting_local(k) for k in SETTING_DEFAULTS}, **_context_levels_local()},
        "status": {k: str(status.get(k) or "") for k in journal.STATUS_FIELDS},
        "needs": [_need(i, name) for i in items if i.get("state") == "open"] + [_need(i, name) for i in closed],
        "journal_at": max([e.get("at") or 0 for e in entries], default=0),
    }


def _setting_local(key):
    value = user_config.section("hooks").get(key)
    return value if _valid(value, SETTING_DEFAULTS[key]) else SETTING_DEFAULTS[key]


def _context_levels_local():
    return {"context_warn_tokens": settings_registry.get("sessions.context_warn_tokens"),
            "context_high_tokens": settings_registry.get("sessions.context_high_tokens"),
            "context_window": settings_registry.get("sessions.context_window")}


def _context_levels(name):
    """(warn, high, window override) for NAME: the mirror's on a remote target, else this machine's settings."""
    mirror = _mirror(name)
    levels = (mirror.get("settings") or {}) if mirror else _context_levels_local()
    warn, high = levels.get("context_warn_tokens"), levels.get("context_high_tokens")
    try:
        window = usage.parse_context_window(levels.get("context_window") or "auto")
    except ValueError:
        window = None
    return (warn if _valid(warn, 0) else usage.CONTEXT_WARN), (high if _valid(high, 0) else usage.CONTEXT_HIGH), window


def _is_pm(name):
    """True when NAME has children (the mirror's answer on a remote target). Only a PM is told to hand off:
    a worker's context is compacted by the agent itself."""
    mirror = _mirror(name)
    return bool(mirror.get("is_pm")) if mirror else bool(store.children(name))


def _launch_model(name):
    """The model NAME's agent was launched with, as recorded for resume: the session's own, or the mirror's on a remote target."""
    mirror = _mirror(name)
    return (mirror.get("model") if mirror else (agent_state.read_resume(name) or {}).get("model")) or ""


def _need(item, name):
    return {"id": item["id"], "kind": item.get("kind", "do"), "state": item.get("state"), "text": _clip(item.get("text"), ITEM_MAX),
            "done_at": item.get("done_at") or 0, "other": _closed_by_other(item, name)}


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
    can't overwrite each other's cursors. CHANGE must not read widgets (they take the same lock).
    A session folder that is gone stays gone: FileNotFoundError."""
    with store._locked(name, create=False):
        state = _read_state(name)
        result = change(state)
        store._atomic_write(_state_path(name), json.dumps(state) + "\n")
    return result


def _needs(name):
    """NAME's Needs-me items, normalized: from the gateway's mirror on a remote target, else the store."""
    mirror = _mirror(name)
    if mirror:
        return mirror.get("needs") or []
    return [_need(i, name) for i in widgets.read(name, "needs")["items"]]


def _open_needs(name):
    return [i for i in _needs(name) if i.get("state") == "open"]


def _status_lines(name):
    mirror = _mirror(name)
    status = mirror.get("status") or {} if mirror else journal.status_item(widgets.read(name, "status")["items"]) or {}
    return ["%s: %s" % (k.capitalize(), _clip(status[k], FIELD_MAX)) for k in journal.STATUS_FIELDS
            if (status.get(k) or "").strip()]


def _needs_lines(found):
    lines = ["- %s [%s] %s" % (i["id"], i.get("kind", "do"), _clip(i.get("text"), ITEM_MAX)) for i in found[:MAX_NEEDS]]
    if len(found) > MAX_NEEDS:
        lines.append("- +%d more (devbox needs list)" % (len(found) - MAX_NEEDS))
    return lines


def session_start(name):
    """The status block and open Needs-me items, or None when there is nothing to show."""
    if not _setting(name, "session_state", True):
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


def _journal_newest(name):
    mirror = _mirror(name)
    if mirror:
        return mirror.get("journal_at") or 0
    entries = widgets.read(name, "journal", limit=1)["items"]
    return max([e.get("at") or 0 for e in entries], default=0)


def needs_notice(name):
    """One line per item of NAME's that someone else closed since the last notice, or None. The
    cursor moves past everything seen, so each close is shown once."""
    if not _setting(name, "needs_notice", True):
        return None
    now = _now(name)
    items = _needs(name)

    def advance(state):
        cursor = state.get("needs_seen")
        if not isinstance(cursor, (int, float)):
            state["needs_seen"] = now  # first look: earlier closes are history
            return []
        closed = [i for i in items if i.get("state") in ("done", "dismissed") and (i.get("done_at") or 0) > cursor]
        if closed:
            state["needs_seen"] = max(i["done_at"] for i in closed)
        return sorted(closed, key=lambda i: i["done_at"])

    closed = [i for i in _update_state(name, advance) if i.get("other")]
    if not closed:
        return None
    lines = ["%s %s: %s" % (i["id"], i["state"], _clip(i.get("text"), ITEM_MAX)) for i in closed[:MAX_CLOSED]]
    if len(closed) > MAX_CLOSED:
        lines.append("+%d more" % (len(closed) - MAX_CLOSED))
    return _clip_block(["[devbox state] Needs-me items closed since your last turn: " + "; ".join(lines)], NOTICE_BUDGET)


def start_cursor(name, now=None):
    """Set the closed-item cursor at session start (once), so a tick before the first prompt is seen."""
    now = _now(name) if now is None else now
    _update_state(name, lambda state: state.setdefault("needs_seen", now))


def start_clock(name, now=None):
    """Start the quiet-journal timer for a session that has no entry yet (once), so a long first
    turn is measured from its start."""
    if _setting(name, "journal_reminder", False):
        now = _now(name) if now is None else now
        _update_state(name, lambda state: state.setdefault("clock", now))


def mark_spawn(name, started):
    """Record when NAME's spawn was requested, so the agent's first SessionStart can time it (spawn_seconds)."""
    _update_state(name, lambda state: state.update(spawn_at=started))


def spawn_seconds(name, now=None):
    """Seconds from the spawn request to now, once: the first call after mark_spawn. None when the session
    was not spawned here or the time was already taken."""
    now = time.time() if now is None else now

    def take(state):
        started = state.pop("spawn_at", None)
        return now - started if isinstance(started, (int, float)) and now >= started else None
    return _update_state(name, take)


def journal_reminder(name, now=None):
    """A one-line reminder when the journal has been quiet for `journal_after` seconds, once per
    newest entry (silent until a new one is written); None when off (the default) or not due."""
    if not _setting(name, "journal_reminder", False):
        return None
    now = _now(name) if now is None else now
    newest = _journal_newest(name)

    def due(state):
        last = newest or state.setdefault("clock", now)
        if now - last < _setting(name, "journal_after", JOURNAL_AFTER) or state.get("reminded_for") == last:
            return None
        state["reminded_for"] = last
        return last

    last = _update_state(name, due)
    if last is None:
        return None
    return ("[devbox state] No journal entry for %d min. If you decided, fixed or opened something worth "
            "keeping, run devbox journal add; otherwise carry on." % ((now - last) // 60))


CONTEXT_TEXT = {
    "warn": "[devbox state] Your context is %s tokens (%d%% of the window; about %s).",
    "high": "[devbox state] Your context is %s tokens (%d%% of the window; about %s). "
            "Hand off with devbox succeed at the next milestone: when the current wave's PRs have merged and their "
            "children have ended. Don't ask the user about it.",
}


def context_notice(name, transcript_path):
    """One line when NAME's context first crosses the warning level, and one when it first crosses the high
    level; None otherwise. Dropping below the warning level (a /clear or compaction) re-arms both. Only a PM
    gets one: a worker's agent auto-compacts."""
    if not (transcript_path and _setting(name, "context_notice", True) and _is_pm(name)):
        return None
    last = usage.last_context(transcript_path)
    if not last:
        return None
    warn, high, window = _context_levels(name)
    info = usage.context_level(last["context"], last["model"], warn, high, window, (_launch_model(name),))
    level = info["level"]

    def crossed(state):
        sent = state.get("context_level")
        if level is None:
            state.pop("context_level", None)
            return False
        state["context_level"] = level
        return sent != level and not (sent == "high" and level == "warn")

    if not _update_state(name, crossed):
        return None
    return CONTEXT_TEXT[level] % (_tokens_label(info["context"]), info["pct"], _cost_label(info))


def _cost_label(info):
    """The cost of a warm turn and of a cold wake, as '$0.13 per warm turn, $2.50 per cold wake' ('?' without a price)."""
    return "%s per warm turn, %s per cold wake" % tuple(
        "$%.2f" % info[key] if info[key] is not None else "$?" for key in ("turn_cost", "cold_cost"))


def _tokens_label(tokens):
    """A token count as 287K, or the plain count below a thousand."""
    return "%dK" % round(tokens / 1000) if tokens >= 1000 else str(tokens)
