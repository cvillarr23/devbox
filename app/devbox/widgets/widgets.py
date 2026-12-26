"""Session widget state: sessions/<name>/widgets/<widget>.json (items) or .jsonl (log).

One store behind every sidebar widget, so the dashboard, the `devbox widget` CLI and agent
tools read and write the same records. Each widget is declared in REGISTRY with a shape:

    items  a list of small documents, each with its own `id` and version `v`. A patch is a
           list of ops (add, update, remove, move); an update or remove that names `base_v`
           fails with ItemConflict only when that same item changed, so a user's tick never
           loses to an agent's concurrent add.
    log    append-only JSONL, rotated like events.py. An edit or removal is appended as a
           record that refers to the entry's id; reads fold them in.
    text   the session's notes.md (devbox-notes and the Notes widget keep their own paths).

Every document carries `rev`, which moves on each write, so a reader can poll cheaply.
Writes take the session lock (devbox_store._locked), shared with notes and meta.
"""
import json
import math
import os
import re
import time
import urllib.parse

from devbox.store import devbox_store as store

ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
MAX_ITEMS = 500
ITEM_METADATA = frozenset(("id", "v", "added_by", "updated_by", "created_at", "updated_at", "handed_from", "session", "depth"))
LOG_MAX_BYTES = 1024 * 1024
LOG_DEFAULT_LIMIT = 200
USER = "user"  # the actor for dashboard writes (messages.USER)
AUTO = "auto"  # the actor for entries devbox writes itself (a PR's journal entry)


class ItemConflict(Exception):
    """An op's item changed (or went away) since the caller's base_v."""

    def __init__(self, widget, item_id, item):
        super().__init__("%s item %s changed" % (widget, item_id))
        self.widget, self.item_id, self.item = widget, item_id, item


class RevConflict(Exception):
    """A whole-document write's base_rev is not the current rev."""

    def __init__(self, widget, document):
        super().__init__("%s changed since base_rev" % widget)
        self.widget, self.document = widget, document


class AccessDenied(Exception):
    """An agent asked for a widget of a session that is neither its own nor a descendant's."""


class Field:
    """One writable item field: KIND is text, url or choice; CHOICES and DEFAULT for a choice."""

    def __init__(self, kind="text", max_len=2000, choices=(), default=None, required=False):
        self.kind, self.max_len, self.choices = kind, max_len, tuple(choices)
        self.default, self.required = default, required

    def check(self, key, value):
        if value is None:
            if self.required:
                raise ValueError("%s is required" % key)
            return None
        if not isinstance(value, str):
            raise ValueError("%s must be a string" % key)
        if self.kind == "choice" and value not in self.choices:
            raise ValueError("%s must be one of: %s" % (key, ", ".join(self.choices)))
        if len(value) > self.max_len:
            raise ValueError("%s is longer than %d characters" % (key, self.max_len))
        if self.kind == "url" and value and urllib.parse.urlsplit(value).scheme not in ("http", "https"):
            raise ValueError("%s must be an http(s) URL" % key)
        if self.required and not value.strip():
            raise ValueError("%s is required" % key)
        return value


class Spec:
    """A widget's declaration. OPEN names the states that count as open (hand-up, counters);
    ON_END is what runtime.kill does with its records: archive them with the folder, or
    hand_up the open items to the nearest live ancestor."""

    def __init__(self, shape, fields=None, prefix="", on_end="archive", state_field="", open_states=(),
                 notify_adder=False, closed_at=""):
        self.shape, self.fields, self.prefix, self.on_end = shape, fields or {}, prefix, on_end
        self.state_field, self.open_states, self.notify_adder = state_field, tuple(open_states), notify_adder
        self.closed_at = closed_at  # the item field stamped when its state leaves the open states

    def is_open(self, item):
        return bool(self.state_field) and item.get(self.state_field) in self.open_states

    def describe(self):
        return {"shape": self.shape, "on_end": self.on_end,
                "fields": {k: {"kind": f.kind, "max_len": f.max_len, "required": f.required,
                               **({"choices": list(f.choices)} if f.choices else {}),
                               **({"default": f.default} if f.default is not None else {})}
                           for k, f in self.fields.items()}}


JOURNAL_TYPES = ("note", "command", "link", "pr", "fix", "decision", "release", "handoff",
                 "plan", "progress", "blocker", "question")
# What an ancestor sees of its subtree's journal by default: the outcomes, not the play-by-play.
CURATED_TYPES = ("decision", "pr", "release", "fix", "blocker", "handoff")
# The agent log (#40) is the journal filtered to these types.
AGENT_TYPES = ("plan", "progress", "blocker", "question", "handoff")
# pr_watcher.LIFECYCLES, repeated here so the store does not import the watcher.
PR_STATES = ("draft", "ready", "checks_failed", "changes_requested", "approved", "merge_ready", "merged", "closed")
STATUS_ID = "status"  # the status widget's one item

REGISTRY = {
    "notes": Spec("text"),
    "needs": Spec("items", {
        "text": Field(required=True),
        "kind": Field("choice", choices=("do", "check", "decide"), default="do"),
        "state": Field("choice", choices=("open", "done", "dismissed"), default="open"),
        "key": Field(max_len=200),
        "link": Field("url", max_len=2048),
        "command": Field(),
        "note": Field(),
    }, prefix="n", on_end="hand_up", state_field="state", open_states=("open",), notify_adder=True,
        closed_at="done_at"),
    "todo": Spec("items", {
        "text": Field(required=True),
        "state": Field("choice", choices=("pending", "in_progress", "done", "blocked"), default="pending"),
        "note": Field(),  # why a step is blocked
        "src": Field("choice", choices=("claude", "")),  # set on steps mirrored from Claude Code's TodoWrite
        "cc": Field("choice", choices=("pending", "in_progress", "completed", "")),  # the status Claude last reported
        "cc_text": Field(),  # the TodoWrite content the step was added for; TodoWrite matches on it
    }, prefix="t", state_field="state", open_states=("pending", "in_progress", "blocked")),
    "journal": Spec("log", {
        "type": Field("choice", choices=JOURNAL_TYPES, default="note"),
        "text": Field(max_len=8000),
        "link": Field("url", max_len=2048),
        "command": Field(),
        "pr": Field(max_len=200),
        "state": Field("choice", choices=PR_STATES),
        "output": Field(max_len=4000),
        "problem": Field(),
        "why": Field(),
        "tags": Field(max_len=500),
    }, prefix="j"),
    # The hand-off status block: one item, replaced on each hand-off and read after a resume.
    "status": Spec("items", {
        # Together, with their labels, they fit the 8000-character handoff journal entry.
        "goal": Field(max_len=1000),
        "state": Field(max_len=3000),
        "next": Field(max_len=3000),
    }, prefix="s"),
    # A work manager's board: the efforts' priority order and the dependencies between them (board.py).
    "board": Spec("items", {
        "kind": Field("choice", choices=("effort", "dep"), default="effort"),
        "effort": Field(max_len=64, required=True),
        "uid": Field(max_len=64),
        "on": Field(max_len=64),
        "on_uid": Field(max_len=64),
        "note": Field(max_len=500),
    }, prefix="b"),
}


def spec(widget):
    if widget not in REGISTRY:
        raise ValueError("unknown widget: %r (known: %s)" % (widget, ", ".join(sorted(REGISTRY))))
    return REGISTRY[widget]


def actor(session, pane=None, uid=None):
    """The record of who wrote: {"session"} for the user, {"session", "pane", "uid"} for an agent.
    The uid tells a later session that reuses the name apart from the one that wrote."""
    return {"session": session, **({"pane": str(pane)} if pane not in (None, "") else {}),
            **({"uid": uid} if uid else {})}


# --- paths and files ---------------------------------------------------------

def _dir(name):
    return os.path.join(store.session_dir(name), "widgets")


def _path(name, widget):
    return os.path.join(_dir(name), widget + (".jsonl" if REGISTRY[widget].shape == "log" else ".json"))


def _meta_path(name, widget):
    """A log widget's {rev, seq}: an append-only file has nowhere else to keep them."""
    return os.path.join(_dir(name), widget + ".meta.json")


def _ensure_dir(name):
    path = _dir(name)
    if not os.path.isdir(path):
        os.makedirs(path, exist_ok=True)
        store._hand_to_owner(path)


def _load_json(path, default):
    try:
        value = json.loads(store._read(path) or "null")
    except ValueError:
        return default
    return value if isinstance(value, dict) else default


def _write_json(name, path, value):
    _ensure_dir(name)
    store._atomic_write(path, json.dumps(value, separators=(",", ":")) + "\n")


# --- reads ------------------------------------------------------------------

def read(name, widget, type=None, limit=None):
    """{widget, shape, rev, items} (or {.., content, version} for text). TYPE (one type, or several
    separated by commas) and LIMIT filter a log. A session that ended reads as empty, and the read does not
    bring its folder back."""
    shape = spec(widget).shape
    if shape == "text":
        content, version = store.read_notes(name)
        return {"widget": widget, "shape": shape, "rev": version, "content": content, "version": version}
    try:
        with store._locked(name, create=False):
            rev, entries = _read_locked(name, widget, shape)
    except FileNotFoundError:
        rev, entries = 0, []
    if shape == "items":
        return {"widget": widget, "shape": shape, "rev": rev, "items": entries}
    if type:
        wanted = set(type.split(","))
        entries = [e for e in entries if e.get("type") in wanted]
    limit = LOG_DEFAULT_LIMIT if limit is None else limit
    return {"widget": widget, "shape": shape, "rev": rev, "items": entries[-limit:] if limit else entries}


def _read_locked(name, widget, shape):
    """(rev, items) of an items or log widget; caller holds the lock."""
    if shape == "items":
        doc = _items_doc(name, widget)
        return doc["rev"], doc["items"]
    return _load_json(_meta_path(name, widget), {}).get("rev", 0), _log_entries(name, widget)


def document_now(name, widget):
    """An items widget's {rev, items}, read without the session lock: writes are atomic, so one read
    is consistent, and a folder that is being archived is not recreated by the read."""
    doc = _items_doc(name, widget)
    return {"rev": doc["rev"], "items": doc["items"]}


def revs(name):
    """{widget: rev} for every registered widget: one cheap read for a poller."""
    found = {}
    for widget, s in REGISTRY.items():
        if s.shape == "text":
            found[widget] = store.read_notes(name)[1]
        elif s.shape == "items":
            found[widget] = _load_json(_path(name, widget), {}).get("rev", 0)
        else:
            found[widget] = _load_json(_meta_path(name, widget), {}).get("rev", 0)
    return found


def listing(name):
    """{widgets: {widget: its declaration and current rev}} for NAME."""
    current = revs(name)
    return {"widgets": {w: {**s.describe(), "rev": current[w]} for w, s in REGISTRY.items()}}


def limit_arg(value):
    """A `limit` from a query string or JSON: None (the default) or a count, 0 meaning all."""
    if value in (None, ""):
        return None
    if isinstance(value, bool) or not str(value).isdigit():
        raise ValueError("limit must be a whole number")
    return int(value)


def subtree_sessions(root, live, depth=10):
    """[(session, depth)] for ROOT and its live descendants, breadth first, down to DEPTH levels."""
    children = _live_children(live)
    found, level = {}, [root]
    for d in range(depth + 1):
        following = []
        for name in level:
            if name not in found:
                found[name] = d
                following.extend(children.get(name, ()))
        level = following
    return list(found.items())


def _live_children(live):
    """{parent: [child]} over the LIVE sessions' metas, read once (store.children reads every
    session's meta per call). Links that no longer hold and scratch shells are left out."""
    children = {}
    for name in sorted(live):
        try:
            meta = store.read_meta(name)
        except (OSError, ValueError):
            continue
        if meta["kind"] != "shell" and store.link_valid(meta):
            children.setdefault(store.parent_session(meta), []).append(name)
    return children


def read_subtree(root, widget, live, type=None, limit=None):
    """ROOT's WIDGET and every live descendant's, as one list of items tagged {session, depth},
    with {session: rev} so a poller sees which session moved. A log's entries are merged oldest
    first and LIMIT applies to the merged list; items keep each session's order, nearest first."""
    shape = spec(widget).shape
    if shape == "text":
        raise ValueError("%s has no subtree view: read each session's" % widget)
    limit = LOG_DEFAULT_LIMIT if limit is None else limit
    items, revisions = [], {}
    for name, depth in subtree_sessions(root, live):
        # The merged log's newest LIMIT entries are among each session's newest LIMIT.
        doc = read(name, widget, type, limit if shape == "log" else 0)
        revisions[name] = doc["rev"]
        items.extend({**item, "session": name, "depth": depth} for item in doc["items"])
        if shape == "log":
            items = _newest(items, limit)
    return {"widget": widget, "shape": shape, "scope": "subtree", "revs": revisions, "items": items}


def _newest(entries, limit):
    """ENTRIES sorted oldest first, keeping the newest LIMIT (all for 0)."""
    entries.sort(key=lambda e: e.get("at") or 0)
    return entries[-limit:] if limit else entries


_counter_cache = {}  # session -> (file stamps, counters)


def counters(name):
    """{needs_open, todo: {done, total}, blockers, widget_revs} for the tree's badges, read again
    only when one of NAME's widget files changes (the status hub asks every second)."""
    stamps = tuple(_stamp(p) for p in _counted_files(name))
    cached = _counter_cache.get(name)
    if cached and cached[0] == stamps:
        return cached[1]
    needs = _items_doc(name, "needs")["items"]
    todo = _items_doc(name, "todo")["items"]
    found = {"needs_open": sum(1 for i in needs if REGISTRY["needs"].is_open(i)),
             "todo": {"done": sum(1 for i in todo if i.get("state") == "done"), "total": len(todo)},
             "blockers": sum(1 for i in todo if i.get("state") == "blocked"),
             "widget_revs": revs(name)}
    _counter_cache[name] = (stamps, found)
    return found


def _counted_files(name):
    return [_path(name, "needs"), _path(name, "todo"), _path(name, "status"), _path(name, "board"),
            _meta_path(name, "journal"), store.notes_path(name)]


def _stamp(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def _items_doc(name, widget):
    doc = _load_json(_path(name, widget), {})
    items = doc.get("items")
    return {"rev": int(doc.get("rev", 0)), "seq": int(doc.get("seq", 0)),
            "items": [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []}


# --- item writes ------------------------------------------------------------

def patch(name, widget, ops, by, base_rev=None):
    """Apply OPS to NAME's WIDGET as BY (see actor()), all or none; with BASE_REV (an items widget), only
    if nothing was written since that rev (RevConflict), which is what guards a patch against additions
    made after its read. Returns
    {rev, items, changes}; CHANGES is [{op, before, after}] for the hooks that react to writes."""
    s = spec(widget)
    if not isinstance(ops, list) or not ops:
        raise ValueError("ops must be a non-empty list")
    if s.shape == "text":
        return _text_patch(name, widget, ops)
    with store._locked(name):
        if s.shape == "log":
            return _log_patch(name, widget, s, ops, by)
        doc = _items_doc(name, widget)
        if base_rev is not None and base_rev != doc["rev"]:
            raise RevConflict(widget, {"rev": doc["rev"], "items": doc["items"]})
        changes = [_apply(widget, s, doc, op, by) for op in ops]
        doc["rev"] += 1
        _write_json(name, _path(name, widget), doc)
    return {"rev": doc["rev"], "items": doc["items"], "changes": [c for c in changes if c]}


def set_items(name, widget, items, by, base_rev=None):
    """Replace the whole item list (a reorder-and-edit from one editor). With BASE_REV, refuse
    (RevConflict) if anything changed since. Items keep their id and version when unchanged."""
    s = spec(widget)
    if s.shape == "text":
        raise ValueError("use content and base_version to write %s" % widget)
    if s.shape == "log":
        raise ValueError("%s is append-only: use patch" % widget)
    if not isinstance(items, list):
        raise ValueError("items must be a list")
    with store._locked(name):
        doc = _items_doc(name, widget)
        if base_rev is not None and base_rev != doc["rev"]:
            raise RevConflict(widget, {"rev": doc["rev"], "items": doc["items"]})
        before = doc["items"]
        doc["items"] = _replaced_items(widget, s, doc, items, by)
        doc["rev"] += 1
        _write_json(name, _path(name, widget), doc)
    return {"rev": doc["rev"], "items": doc["items"], "changes": _list_changes(before, doc["items"])}


def _list_changes(before, after):
    """The updates and removals a whole-list replace made, in patch()'s {op, before, after} form."""
    now = {i["id"]: i for i in after}
    changes = [{"op": "update", "before": i, "after": now[i["id"]]} for i in before
               if i["id"] in now and now[i["id"]]["v"] != i["v"]]
    return changes + [{"op": "remove", "before": i, "after": None} for i in before if i["id"] not in now]


def _replaced_items(widget, s, doc, items, by):
    old = {i["id"]: i for i in doc["items"]}
    # Generated ids steer clear of the ids the replacement itself names.
    named = [{"id": g["id"]} for g in items if isinstance(g, dict) and isinstance(g.get("id"), str) and g["id"] not in old]
    ids = {"seq": doc["seq"], "items": doc["items"] + named}
    fresh = []
    for given in items:
        if not isinstance(given, dict):
            raise ValueError("each item must be an object")
        current = old.get(given.get("id"))
        _check_replacement_keys(s, given)
        fields = {k: v for k, v in given.items() if k in s.fields}
        fresh.append(_updated(s, current, fields, by) if current else _new_item(widget, s, ids, given.get("id"), fields, by))
    doc["seq"] = ids["seq"]
    _check_unique(fresh)
    return fresh


def _check_replacement_keys(s, given):
    """A replacement item may carry what a GET returns (its metadata), so a round trip works, but any
    other key is a typo for a field and is refused rather than dropped."""
    unknown = set(given) - set(s.fields) - ITEM_METADATA - {s.closed_at}
    if unknown:
        raise ValueError("unknown field: %s" % ", ".join(sorted(unknown)))


def _check_unique(items):
    ids = [i["id"] for i in items]
    if len(ids) != len(set(ids)):
        raise ValueError("item ids must be unique")
    if len(ids) > MAX_ITEMS:
        raise ValueError("at most %d items" % MAX_ITEMS)


def _apply(widget, s, doc, op, by):
    if not isinstance(op, dict):
        raise ValueError("each op must be an object")
    kind = op.get("op")
    if kind == "add":
        item = _new_item(widget, s, doc, op.get("id"), op.get("fields") or {}, by)
        doc["items"].insert(_index(doc, op.get("before")), item)
        _check_unique(doc["items"])
        return {"op": "add", "before": None, "after": item}
    if kind not in ("update", "remove", "move"):
        raise ValueError("op must be add, update, remove or move")
    current = _current(widget, doc, op)
    if kind == "move":
        doc["items"].remove(current)
        doc["items"].insert(_index(doc, op.get("before")), current)
        return None  # order only: an item's version, and so its holders' base_v, stay valid
    if kind == "remove":
        doc["items"].remove(current)
        return {"op": "remove", "before": current, "after": None}
    updated = _updated(s, current, op.get("fields") or {}, by)
    if updated is current:
        return None  # the same values again (a retried tick): nothing changed, nobody to tell
    doc["items"][doc["items"].index(current)] = updated
    return {"op": "update", "before": current, "after": updated}


def _current(widget, doc, op):
    """The item OP names, after its base_v check. A missing item is a conflict too: someone removed it."""
    item = next((i for i in doc["items"] if i.get("id") == op.get("id")), None)
    base_v = op.get("base_v")
    if item is None:
        if base_v is None:
            raise ValueError("no %s item %r" % (widget, op.get("id")))
        raise ItemConflict(widget, op.get("id"), None)
    if base_v is not None and base_v != item["v"]:
        raise ItemConflict(widget, item["id"], item)
    return item


def _index(doc, before):
    """Where an item goes: in front of the item BEFORE names, else at the end."""
    if before in (None, ""):
        return len(doc["items"])
    for i, item in enumerate(doc["items"]):
        if item["id"] == before:
            return i
    raise ValueError("no item %r to place before" % (before,))


def _new_item(widget, s, doc, item_id, fields, by):
    if item_id in (None, ""):
        item_id = _free_id(widget, s, doc)
    else:
        doc["seq"] += 1  # an explicit id still takes a sequence number, as before
    if not isinstance(item_id, str) or not ID_RE.match(item_id):
        raise ValueError("id must be 1-64 letters, digits or _.:-")
    now = time.time()
    return {"id": item_id, "v": 1, **_fields(s, fields, defaults=True),
            "added_by": by, "updated_by": by, "created_at": now, "updated_at": now}


def _updated(s, item, fields, by):
    changed = _fields(s, fields)
    merged = {**item, **changed}
    if merged == item:
        return item
    now = time.time()
    return _stamp_closed(s, item, {**merged, "v": item["v"] + 1, "updated_by": by, "updated_at": now}, now)


def _stamp_closed(s, before, after, now):
    """AFTER with its closed_at field set when it just left the open states, and dropped when it reopened."""
    if not s.closed_at or s.is_open(before) == s.is_open(after):
        return after
    if s.is_open(after):
        return {k: v for k, v in after.items() if k != s.closed_at}
    return {**after, s.closed_at: now}


def _fields(s, fields, defaults=False):
    """FIELDS checked against the spec; DEFAULTS fills the ones a new item leaves out."""
    if not isinstance(fields, dict):
        raise ValueError("fields must be an object")
    unknown = set(fields) - set(s.fields)
    if unknown:
        raise ValueError("unknown field: %s" % ", ".join(sorted(unknown)))
    clean = {k: s.fields[k].check(k, v) for k, v in fields.items()}
    if defaults:
        for key, field in s.fields.items():
            if clean.get(key) is None:
                clean[key] = field.check(key, field.default)
    return {k: v for k, v in clean.items() if v is not None}


# --- log writes -------------------------------------------------------------

def _log_patch(name, widget, s, ops, by):
    """Append one record per op; caller holds the lock. An update or remove names an entry by id."""
    meta = _load_json(_meta_path(name, widget), {})
    seq, rev = int(meta.get("seq", 0)), int(meta.get("rev", 0))
    entries = {e["id"]: e for e in _log_entries(name, widget)}
    seq = max(seq, _logged_seq(name, widget))  # once: the metadata write after an append may have been lost
    lines, changes = [], []
    for op in ops:
        if not isinstance(op, dict) or op.get("op") not in ("add", "update", "remove"):
            raise ValueError("a log op must be add, update or remove")
        if op["op"] == "add":
            if op.get("id") not in (None, ""):
                raise ValueError("%s ids are generated: leave id out of an add" % widget)
            seq += 1
            record = {"op": "add", "id": "%s%d" % (s.prefix or widget[0], seq), "at": _entry_time(op), "by": by,
                      **_fields(s, op.get("fields") or {}, defaults=True)}
            changes.append({"op": "add", "before": None, "after": _entry(record)})
        else:
            before = _current(widget, {"items": list(entries.values())}, op)
            record = {"op": op["op"], "ref": before["id"], "at": time.time(), "by": by,
                      **(_fields(s, op.get("fields") or {}) if op["op"] == "update" else {})}
            changes.append({"op": op["op"], "before": before, "after": _folded(before, record)})
        lines.append(record)
        _fold_into(entries, record)
    _append_lines(name, widget, lines)
    _write_json(name, _meta_path(name, widget), {"seq": seq, "rev": rev + 1})
    return {"rev": rev + 1, "items": _log_entries(name, widget)[-LOG_DEFAULT_LIMIT:], "changes": changes}


def _entry_time(op):
    """When an added entry happened: the op's `at` (an import back-dates to a hand-off's date), else now.
    Never in the future."""
    now = time.time()
    at = op.get("at")
    if at is None:
        return now
    if isinstance(at, bool) or not isinstance(at, (int, float)) or not math.isfinite(at) or at > now:
        raise ValueError("at must be a past time, in seconds since the epoch")
    return float(at)


def _logged_seq(name, widget):
    """The largest number an `add` record's id ends in, removed entries included, so a generated id is
    never one a client may still hold."""
    highest = 0
    for p in (_path(name, widget) + ".1", _path(name, widget)):
        try:
            with open(p) as f:
                lines = f.readlines()
        except FileNotFoundError:
            continue
        for line in lines:
            try:
                record = json.loads(line)
            except ValueError:
                continue
            found = re.search(r"\d+$", record["id"]) if isinstance(record, dict) and record.get("op") == "add" and isinstance(record.get("id"), str) else None
            highest = max(highest, int(found.group())) if found else highest
    return highest


def _append_lines(name, widget, records):
    _ensure_dir(name)
    path = _path(name, widget)
    try:
        if os.path.getsize(path) >= LOG_MAX_BYTES:
            os.replace(path, path + ".1")
    except FileNotFoundError:
        pass
    created = not os.path.exists(path)
    with open(path, "a") as f:
        if f.tell() and _ends_torn(path):
            f.write("\n")  # a torn last line must not swallow the record after it
        f.write("".join(json.dumps(r, separators=(",", ":")) + "\n" for r in records))
    if created:
        store._hand_to_owner(path)


def _ends_torn(path):
    with open(path, "rb") as f:
        f.seek(-1, os.SEEK_END)
        return f.read(1) != b"\n"


def _log_entries(name, widget):
    """The log's entries, oldest first, with edits and removals folded in; caller holds the lock."""
    path, entries = _path(name, widget), {}
    for p in (path + ".1", path):
        try:
            with open(p) as f:
                lines = f.readlines()
        except FileNotFoundError:
            continue
        for line in lines:
            try:
                record = json.loads(line)
            except ValueError:
                continue  # a torn line
            if isinstance(record, dict):
                _fold_into(entries, record)
    return sorted(entries.values(), key=lambda e: e.get("at") or 0)  # a back-dated import sorts into place


def _entry(record):
    """An `add` record as the entry readers see: version 1, added_by for the writer."""
    entry = {k: v for k, v in record.items() if k not in ("op", "by")}
    return {**entry, "v": 1, "added_by": record.get("by")}


def _folded(entry, record):
    if record["op"] == "remove":
        return None
    fields = {k: v for k, v in record.items() if k not in ("op", "ref", "at", "by")}
    return {**entry, **fields, "v": entry["v"] + 1, "updated_by": record.get("by"), "updated_at": record.get("at")}


def _fold_into(entries, record):
    if record.get("op") == "add" and isinstance(record.get("id"), str):
        entries[record["id"]] = _entry(record)
        return
    current = entries.get(record.get("ref"))
    if current is None:
        return  # its entry rotated away
    after = _folded(current, record)
    if after is None:
        del entries[current["id"]]
    else:
        entries[current["id"]] = after


# --- session end -------------------------------------------------------------

def hand_up(name, ancestor, archive):
    """Move NAME's open items of each hand_up widget to ANCESTOR under new ids, each marked
    handed_from, and log one handoff journal entry there naming ARCHIVE (where NAME's folder
    goes). Returns {widget: count moved}. The caller archives NAME's folder afterwards, so the
    originals stay readable there."""
    uid = store.ensure_uid(name)
    moved = {}
    for widget, s in REGISTRY.items():
        if s.on_end != "hand_up" or s.shape != "items":
            continue
        with store._locked(name):
            items = [i for i in _items_doc(name, widget)["items"] if s.is_open(i)]
        if items:
            _adopt(ancestor, widget, s, items, {"session": name, "uid": uid, "at": time.time()})
            moved[widget] = len(items)
    if moved:
        counts = ", ".join("%d open %s" % (n, w) for w, n in moved.items())
        patch(ancestor, "journal", [{"op": "add", "fields": {
            "type": "handoff", "text": "%s ended: %s handed up. Its records are archived at %s" % (name, counts, archive)}}],
            actor(name))
    return moved


def _adopt(ancestor, widget, s, items, origin):
    with store._locked(ancestor):
        doc = _items_doc(ancestor, widget)
        for item in items:
            doc["items"].append({**item, "id": _free_id(widget, s, doc), "v": 1,
                                 "handed_from": {**origin, "id": item["id"]}})
        # No MAX_ITEMS check: a full ancestor still takes every open item rather than lose it to the archive.
        doc["rev"] += 1
        _write_json(ancestor, _path(ancestor, widget), doc)


def _free_id(widget, s, doc):
    """The next generated id that no item holds (an item may carry an id its writer chose)."""
    taken = {i["id"] for i in doc["items"]}
    while True:
        doc["seq"] += 1
        item_id = "%s%d" % (s.prefix or widget[0], doc["seq"])
        if item_id not in taken:
            return item_id


# --- text (notes) ------------------------------------------------------------

def _text_patch(name, widget, ops):
    """Notes take one op: append TEXT as new lines."""
    for op in ops:
        if not isinstance(op, dict) or op.get("op") != "append" or not isinstance(op.get("text"), str):
            raise ValueError("%s takes only {op: append, text}" % widget)
    text = "".join(op["text"] if op["text"].endswith("\n") else op["text"] + "\n" for op in ops)
    return {"rev": store.append_notes(name, text), "changes": []}


def set_text(name, widget, content, base_version=None):
    if spec(widget).shape != "text":
        raise ValueError("%s holds items, not text" % widget)
    if not isinstance(content, str):
        raise ValueError("content must be a string")
    version = store.write_notes(name, content, base_version=base_version)
    return {"rev": version, "version": version}
