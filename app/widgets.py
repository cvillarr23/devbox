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
import os
import re
import time
import urllib.parse

import devbox_store as store

ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
MAX_ITEMS = 500
LOG_MAX_BYTES = 1024 * 1024
LOG_DEFAULT_LIMIT = 200
USER = "user"  # the actor for dashboard writes (messages.USER)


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
                 notify_adder=False):
        self.shape, self.fields, self.prefix, self.on_end = shape, fields or {}, prefix, on_end
        self.state_field, self.open_states, self.notify_adder = state_field, tuple(open_states), notify_adder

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

REGISTRY = {
    "notes": Spec("text"),
    "needs": Spec("items", {
        "text": Field(required=True),
        "kind": Field("choice", choices=("do", "check", "decide"), default="do"),
        "state": Field("choice", choices=("open", "done", "dismissed"), default="open"),
        "key": Field(max_len=200),
        "link": Field("url", max_len=2048),
        "command": Field(),
    }, prefix="n", on_end="hand_up", state_field="state", open_states=("open",), notify_adder=True),
    "todo": Spec("items", {
        "text": Field(required=True),
        "state": Field("choice", choices=("pending", "in_progress", "done", "blocked"), default="pending"),
    }, prefix="t", state_field="state", open_states=("pending", "in_progress", "blocked")),
    "journal": Spec("log", {
        "type": Field("choice", choices=JOURNAL_TYPES, default="note"),
        "text": Field(max_len=8000),
        "link": Field("url", max_len=2048),
        "command": Field(),
        "pr": Field(max_len=200),
    }, prefix="j"),
}


def spec(widget):
    if widget not in REGISTRY:
        raise ValueError("unknown widget: %r (known: %s)" % (widget, ", ".join(sorted(REGISTRY))))
    return REGISTRY[widget]


def actor(session, pane=None):
    """The record of who wrote: {"session"} for the user, {"session", "pane"} for an agent."""
    return {"session": session, **({"pane": str(pane)} if pane not in (None, "") else {})}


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
    """{widget, shape, rev, items} (or {.., content, version} for text). TYPE and LIMIT filter a log."""
    shape = spec(widget).shape
    if shape == "text":
        content, version = store.read_notes(name)
        return {"widget": widget, "shape": shape, "rev": version, "content": content, "version": version}
    with store._locked(name):
        if shape == "items":
            doc = _items_doc(name, widget)
            return {"widget": widget, "shape": shape, "rev": doc["rev"], "items": doc["items"]}
        entries = _log_entries(name, widget)
        rev = _load_json(_meta_path(name, widget), {}).get("rev", 0)
    if type:
        entries = [e for e in entries if e.get("type") == type]
    limit = LOG_DEFAULT_LIMIT if limit is None else limit
    return {"widget": widget, "shape": shape, "rev": rev, "items": entries[-limit:] if limit else entries}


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


def _items_doc(name, widget):
    doc = _load_json(_path(name, widget), {})
    items = doc.get("items")
    return {"rev": int(doc.get("rev", 0)), "seq": int(doc.get("seq", 0)),
            "items": [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []}


# --- item writes ------------------------------------------------------------

def patch(name, widget, ops, by):
    """Apply OPS to NAME's WIDGET as BY (see actor()), all or none. Returns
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
        doc["items"] = _replaced_items(widget, s, doc, items, by)
        doc["rev"] += 1
        _write_json(name, _path(name, widget), doc)
    return {"rev": doc["rev"], "items": doc["items"]}


def _replaced_items(widget, s, doc, items, by):
    old = {i["id"]: i for i in doc["items"]}
    fresh = []
    for given in items:
        if not isinstance(given, dict):
            raise ValueError("each item must be an object")
        current = old.get(given.get("id"))
        fields = {k: v for k, v in given.items() if k in s.fields}
        fresh.append(_updated(s, current, fields, by) if current else _new_item(widget, s, doc, given.get("id"), fields, by))
    _check_unique(fresh)
    return fresh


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
    doc["seq"] += 1
    item_id = item_id if item_id not in (None, "") else "%s%d" % (s.prefix or widget[0], doc["seq"])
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
    return {**merged, "v": item["v"] + 1, "updated_by": by, "updated_at": time.time()}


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
    lines, changes = [], []
    for op in ops:
        if not isinstance(op, dict) or op.get("op") not in ("add", "update", "remove"):
            raise ValueError("a log op must be add, update or remove")
        if op["op"] == "add":
            seq += 1
            record = {"op": "add", "id": "%s%d" % (s.prefix or widget[0], seq), "at": time.time(), "by": by,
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
    return {"rev": rev + 1, "items": list(entries.values())[-LOG_DEFAULT_LIMIT:], "changes": changes}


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
        f.write("".join(json.dumps(r, separators=(",", ":")) + "\n" for r in records))
    if created:
        store._hand_to_owner(path)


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
    return list(entries.values())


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


# --- text (notes) ------------------------------------------------------------

def _text_patch(name, widget, ops):
    """Notes take one op: append TEXT as new lines."""
    for op in ops:
        if not isinstance(op, dict) or op.get("op") != "append" or not isinstance(op.get("text"), str):
            raise ValueError("%s takes only {op: append, text}" % widget)
    for op in ops:
        version = store.append_notes(name, op["text"])
    return {"rev": version, "changes": []}


def set_text(name, widget, content, base_version=None):
    if spec(widget).shape != "text":
        raise ValueError("%s holds items, not text" % widget)
    if not isinstance(content, str):
        raise ValueError("content must be a string")
    version = store.write_notes(name, content, base_version=base_version)
    return {"rev": version, "version": version}
