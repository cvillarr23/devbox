"""Per-session devbox state: <state>/sessions/<name>/{meta.json,notes.md}.

Shared by the dashboard (runs as root) and the devbox-notes CLI (runs as the
session user inside zellij), so both go through the same flock + atomic
replace and can't interleave a browser save with an agent append. Files
written as root are handed to whoever owns sessions/, so the CLI can still
write them afterwards.
"""
import contextlib
import fcntl
import hashlib
import json
import os
import re
import tempfile
import time
import traceback
import urllib.parse
import uuid
from devbox.agents import agent_process
from devbox.agents import codex_daemon
from devbox.agents import hook_signals
from devbox.agents import proc_info
from devbox.agents import prompt_templates
from devbox.store import pane_layouts
from devbox.store import work_items

NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
PARENT_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}(:[0-9]+)?$")
MESSAGE_KINDS = ("update", "question", "blocker", "contract", "review", "done", "github")
MESSAGE_SETTING_KEYS = ("nudge", "quiet")
META_DEFAULTS = {"title": "", "description": "", "cwd": "", "color": "", "parent": "", "kind": "", "messages": {},
                "uid": "", "parent_uid": "", "merge_policy": "off", "work_item": {}, "handoff": "on", "prs": [], "layout": {},
                "auto_nudge": False, "auto_approve_plans": False}
BOOL_META_KEYS = ("auto_nudge", "auto_approve_plans")
META_MAX_LEN = {"title": 80, "description": 500, "cwd": 4096, "color": 7, "parent": 80, "kind": 16,
                "uid": 64, "parent_uid": 64, "merge_policy": 16, "handoff": 8}
LAYOUT_KEYS = ("order", "hidden", "closed")
WIDGET_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
MAX_LAYOUT_WIDGETS = 40
PR_REF_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#[0-9]{1,9}$")
MAX_PRS = 20
GONE_UID = "gone"  # a parent_uid no session ever has: the link was found dangling
# What the PR watcher may do with a PM's children's PRs. Only the dashboard sets it (a user action).
MERGE_POLICIES = ("off", "auto-merge", "merge-when-ready")
# `off` makes the devbox-handoff skill a no-op for the session.
HANDOFF_MODES = ("on", "off")


class InvalidMeta(ValueError):
    pass


class Conflict(Exception):
    """Notes changed since the caller's base_version."""

    def __init__(self, content, version):
        super().__init__("notes changed since base_version")
        self.content = content
        self.version = version


class AttentionConflict(Exception):
    """The attention record changed since the caller's base_rev."""

    def __init__(self, record):
        super().__init__("attention changed since base_rev")
        self.record = record


def state_dir():
    return os.environ.get("DEVBOX_STATE_DIR", "/data")


def public_base_url():
    """The externally reachable origin from DEVBOX_PUBLIC_URL, or '' when unset."""
    return os.environ.get("DEVBOX_PUBLIC_URL", "").rstrip("/")


def public_view_url(name, **query):
    base = public_base_url()
    if not base:
        return ""
    url = f"{base}/view/{name}"
    return f"{url}?{urllib.parse.urlencode(query)}" if query else url


def sessions_root():
    return os.path.join(state_dir(), "sessions")


def valid_name(name):
    return isinstance(name, str) and bool(NAME_RE.match(name))


# Names no session may take: `user` is the sender of messages the dashboard
# sends on the user's behalf (messages.USER).
RESERVED_NAMES = frozenset({"user"})


def valid_new_name(name):
    """A name a new session may take: valid, and not reserved."""
    return valid_name(name) and name not in RESERVED_NAMES


def session_dir(name):
    if not valid_name(name):
        raise ValueError("invalid session name: %r" % (name,))
    return os.path.join(sessions_root(), name)


def notes_path(name):
    return os.path.join(session_dir(name), "notes.md")


def _hand_to_owner(path):
    # Root writes (the dashboard) would otherwise leave files the session
    # user's CLI can't replace; sessions/ itself is created owned by them.
    if os.geteuid() != 0:
        return
    st = os.stat(sessions_root())
    os.chown(path, st.st_uid, st.st_gid)


def _ensure_dir(name):
    d = session_dir(name)
    if not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
        _hand_to_owner(d)
    return d


@contextlib.contextmanager
def _locked(name, create=True):
    """The session lock. With CREATE False a session folder that is gone stays gone: FileNotFoundError."""
    lock = os.path.join(_ensure_dir(name) if create else session_dir(name), ".lock")
    with open(lock, "a") as f:
        _hand_to_owner(lock)
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _atomic_write(path, text, mode=0o644):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    try:
        with os.fdopen(fd, "w") as f:
            os.fchmod(f.fileno(), mode)
            f.write(text)
        _hand_to_owner(tmp)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


def _read(path):
    try:
        with open(path) as f:
            return f.read()
    except FileNotFoundError:
        return ""


def _version(content):
    return hashlib.sha256(content.encode()).hexdigest()[:16]


def read_meta(name):
    meta = dict(META_DEFAULTS)
    raw = _read(os.path.join(session_dir(name), "meta.json"))
    if raw:
        stored = json.loads(raw)
        meta.update({k: v for k, v in stored.items() if k in META_DEFAULTS})
    return meta


def _validate_messages_setting(value):
    """`messages` is {"nudge": [kinds], "quiet": [kinds]}; {} clears it."""
    if not isinstance(value, dict):
        raise InvalidMeta("messages must be an object")
    for key, kinds in value.items():
        if key not in MESSAGE_SETTING_KEYS:
            raise InvalidMeta("unknown messages field: %s" % key)
        if not isinstance(kinds, list) or any(k not in MESSAGE_KINDS for k in kinds):
            raise InvalidMeta("messages.%s must be a list of: %s" % (key, ", ".join(MESSAGE_KINDS)))


def _validate_prs(value):
    if not isinstance(value, list) or len(value) > MAX_PRS:
        raise InvalidMeta("prs must be a list of at most %d owner/repo#N refs" % MAX_PRS)
    for ref in value:
        if not isinstance(ref, str) or not PR_REF_RE.match(ref):
            raise InvalidMeta("prs entries must look like owner/repo#N")
    if len(set(value)) != len(value):
        raise InvalidMeta("prs must not repeat a PR")


def _validate_layout(value):
    """`layout` is the session's widget override: {"order": [ids], "hidden": [ids], "closed": {id: bool}};
    {} clears it back to the defaults for the session's level."""
    if not isinstance(value, dict):
        raise InvalidMeta("layout must be an object")
    for key in value:
        if key not in LAYOUT_KEYS:
            raise InvalidMeta("unknown layout field: %s" % key)
    for key in ("order", "hidden"):
        ids = value.get(key, [])
        if not isinstance(ids, list) or len(ids) > MAX_LAYOUT_WIDGETS or not all(isinstance(i, str) and WIDGET_ID_RE.match(i) for i in ids):
            raise InvalidMeta("layout.%s must be a list of widget ids" % key)
        if len(set(ids)) != len(ids):
            raise InvalidMeta("layout.%s must not repeat a widget" % key)
    closed = value.get("closed", {})
    if not isinstance(closed, dict) or len(closed) > MAX_LAYOUT_WIDGETS or not all(WIDGET_ID_RE.match(k) and isinstance(v, bool) for k, v in closed.items()):
        raise InvalidMeta("layout.closed must map widget ids to true or false")


def _validate(patch):
    for key, value in patch.items():
        if key not in META_DEFAULTS:
            raise InvalidMeta("unknown field: %s" % key)
        if key == "messages":
            _validate_messages_setting(value)
            continue
        if key == "prs":
            _validate_prs(value)
            continue
        if key == "layout":
            _validate_layout(value)
            continue
        if key in BOOL_META_KEYS:
            if not isinstance(value, bool):
                raise InvalidMeta("%s must be true or false" % key)
            continue
        if key == "work_item":
            problem = work_items.validate(value)
            if problem:
                raise InvalidMeta(problem)
            continue
        if not isinstance(value, str):
            raise InvalidMeta("%s must be a string" % key)
        if len(value) > META_MAX_LEN[key]:
            raise InvalidMeta("%s is longer than %d characters" % (key, META_MAX_LEN[key]))
    color = patch.get("color")
    if color and not HEX_COLOR_RE.match(color):
        raise InvalidMeta("color must look like #rrggbb")
    if patch.get("kind") not in (None, "", "shell"):
        raise InvalidMeta("kind must be empty or shell")
    if patch.get("merge_policy") not in (None, *MERGE_POLICIES):
        raise InvalidMeta("merge_policy must be one of: " + ", ".join(MERGE_POLICIES))
    if patch.get("handoff") not in (None, *HANDOFF_MODES):
        raise InvalidMeta("handoff must be one of: " + ", ".join(HANDOFF_MODES))
    parent = patch.get("parent")
    if parent and not PARENT_RE.match(parent):
        raise InvalidMeta("parent must look like session or session:pane")
    cwd = patch.get("cwd")
    if cwd and not (os.path.isabs(cwd) and os.path.isdir(cwd)):
        raise InvalidMeta("cwd must be an existing absolute directory")


def update_meta(name, patch):
    _validate(patch)
    if "parent" in patch and "parent_uid" not in patch:
        # A link written by name alone is pinned to the parent as it is now; none, or a missing parent, clears it.
        parent = parent_session(patch)
        patch = {**patch, "parent_uid": (ensure_uid(parent, create=True) or GONE_UID) if parent and valid_name(parent) else ""}
    with _locked(name):
        meta = read_meta(name)
        meta.update(patch)
        _atomic_write(os.path.join(session_dir(name), "meta.json"), json.dumps(meta, indent=2) + "\n")
    return meta


def replace_meta(name, meta):
    """Store META as NAME's whole meta.json. The gateway mirrors its copy to a remote
    target this way; its cwd is a gateway path, so cwd isn't checked here."""
    clean = {k: meta[k] for k in META_DEFAULTS if k in meta}
    _validate({k: v for k, v in clean.items() if k != "cwd"})
    with _locked(name):
        _atomic_write(os.path.join(session_dir(name), "meta.json"),
                      json.dumps({**META_DEFAULTS, **clean}, indent=2) + "\n")


def archive_session(name, uid):
    """Move NAME's folder to sessions/.archive (helper side, once the gateway has ended the session); True when
    it moved. Only while the folder still belongs to UID: another gateway, or a later session, may use the name."""
    try:
        with _locked(name, create=False):
            if not uid or read_meta(name)["uid"] != uid:
                return False
            archive = os.path.join(sessions_root(), ".archive")
            if not os.path.isdir(archive):
                os.makedirs(archive, exist_ok=True)
                _hand_to_owner(archive)
            os.rename(session_dir(name), os.path.join(archive, "%s-%d" % (name, time.time_ns())))
            return True
    except FileNotFoundError:
        return False


def parent_session(meta):
    """The session half of a meta `parent` link ("session" or "session:pane")."""
    return meta.get("parent", "").partition(":")[0]


def ensure_uid(name, create=False):
    """NAME's uid, giving the session a random one the first time. "" when the session has no folder,
    unless CREATE says NAME is a live session that just hasn't written anything yet."""
    try:
        with _locked(name, create):
            meta = read_meta(name)
            if not meta["uid"]:
                meta["uid"] = uuid.uuid4().hex
                _atomic_write(os.path.join(session_dir(name), "meta.json"), json.dumps(meta, indent=2) + "\n")
            return meta["uid"]
    except FileNotFoundError:
        if create:
            raise
        return ""


def link_valid(meta):
    """True when META's parent link names a session that still is the one linked to.

    A link holds only while the parent's current uid is the `parent_uid` stamped at link time, so a
    later session reusing the parent's name doesn't inherit its children. A link with no `parent_uid`
    (made before uids) holds by name until it is stamped."""
    parent = parent_session(meta)
    if not (parent and valid_name(parent)) or meta["parent_uid"] == GONE_UID:
        return False
    if not meta["parent_uid"]:
        return True  # a legacy link, trusted by name until stamp_legacy_links pins it
    return os.path.isdir(session_dir(parent)) and ensure_uid(parent) == meta["parent_uid"]


def would_cycle(child, parent):
    """True when linking CHILD under PARENT would make a session its own ancestor."""
    seen = set()
    while parent and parent not in seen:
        if parent == child:
            return True
        seen.add(parent)
        try:
            meta = read_meta(parent)
        except (OSError, ValueError):
            return False
        parent = parent_session(meta) if link_valid(meta) else ""
    return False


def set_parent(child, link):
    """Link CHILD under LINK ("session" or "session:pane"), stamping the parent's uid and CHILD's own."""
    ensure_uid(child, create=True)
    puid = ensure_uid(parent_session({"parent": link}), create=True)
    if not puid:
        raise InvalidMeta("unknown parent session")
    return update_meta(child, {"parent": link, "parent_uid": puid})


def clear_parent(child):
    return update_meta(child, {"parent": "", "parent_uid": ""})


def stamp_legacy_links(running):
    """The once-on-upgrade rule: a link without `parent_uid` is stamped if its parent is in RUNNING,
    and marked gone otherwise. Gives every session a uid. Returns the names changed."""
    changed = []
    root = sessions_root()
    for entry in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        if not valid_name(entry):
            continue
        try:
            ensure_uid(entry)
            meta = read_meta(entry)
        except (OSError, ValueError):
            continue
        if meta["parent"] and not meta["parent_uid"]:
            parent = parent_session(meta)
            uid = ensure_uid(parent, create=True) if parent in running and valid_name(parent) else ""
            update_meta(entry, {"parent_uid": uid or GONE_UID})
            changed.append(entry)
    return changed


def child_links(parent, shells=False):
    """{child session: its recorded `parent` string} for sessions linked to `parent`.

    Scratch shells (`kind: shell`) are the parent's, not its children: nudges, messages, waits and
    the spawn limit never see them unless SHELLS is true. Links whose parent_uid no longer matches are skipped."""
    links = {}
    root = sessions_root()
    for entry in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        if not valid_name(entry):
            continue
        try:
            meta = read_meta(entry)
        except (OSError, ValueError):
            continue
        if meta["parent"].partition(":")[0] == parent and (shells or meta["kind"] != "shell") and link_valid(meta):
            links[entry] = meta["parent"]
    return links


def ancestors(name, limit=None):
    """NAME's parent, grandparent and so on, nearest first, through links that still hold. Without
    LIMIT it walks to the root (a cycle stops it), so a descendant at any depth finds its ancestor."""
    found, current = [], name
    while limit is None or len(found) < limit:
        try:
            meta = read_meta(current)
        except (OSError, ValueError):
            break
        parent = parent_session(meta) if link_valid(meta) else ""
        if not parent or parent == name or parent in found:
            break
        found.append(parent)
        current = parent
    return found


def link_to_live_ancestor(name, live):
    """The parent link ("session" or "session:pane") that reaches NAME's nearest ancestor in LIVE: the
    link of the last hop on the way up, so a pane the hop names is kept. None when no ancestor is live."""
    ancestors_up = ancestors(name)
    for i, ancestor in enumerate(ancestors_up):
        if ancestor in live:
            return read_meta(name if i == 0 else ancestors_up[i - 1])["parent"]
    return None


MAX_SUCCESSIONS = 500


def _successions_path():
    return os.path.join(state_dir(), "successions.json")


def successions():
    """{old session: {to, from_uid, to_uid, at}} for every session handed over by `devbox succeed`."""
    raw = _read(_successions_path())
    try:
        found = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def record_succession(old, new):
    """Record that NEW took over from OLD, pinned to both uids, so an ended OLD's messages and page go to NEW.
    Keeps the newest MAX_SUCCESSIONS."""
    entry = {"to": new, "from_uid": ensure_uid(old, create=True), "to_uid": ensure_uid(new, create=True), "at": time.time()}
    found = {k: v for k, v in successions().items() if k != old}  # only the gateway writes it, from its one event loop
    found[old] = entry
    kept = dict(sorted(found.items(), key=lambda kv: kv[1].get("at", 0))[-MAX_SUCCESSIONS:])
    os.makedirs(state_dir(), exist_ok=True)
    _atomic_write(_successions_path(), json.dumps(kept, indent=2) + "\n")
    return entry


def successor_of(name, live):
    """The live session that took over NAME, following a chain of successions (A to B to C); None when
    NAME is live itself or has no live successor. A hop holds only while the next session still has the
    uid it had at hand-over, so a later session reusing a successor's name inherits nothing."""
    found, current, seen = successions(), name, set()
    while current not in live:
        hop = found.get(current)
        if not hop or current in seen or ensure_uid(hop["to"]) != hop.get("to_uid"):
            return None
        seen.add(current)
        current = hop["to"]
    return None if current == name else current


def children(parent):
    """Names of sessions whose meta links to `parent`, scratch shells excluded."""
    return list(child_links(parent))


def shells(parent):
    """Names of PARENT's scratch shells."""
    return [n for n in child_links(parent, shells=True) if read_meta(n)["kind"] == "shell"]


def read_notes(name):
    content = _read(notes_path(name))
    return content, _version(content)


def write_notes(name, content, base_version=None):
    """Replace the notes. With base_version, refuse (Conflict) if the file
    changed since the caller read it; without it, overwrite unconditionally."""
    with _locked(name):
        current, version = read_notes(name)
        if base_version is not None and base_version != version:
            raise Conflict(current, version)
        _atomic_write(notes_path(name), content)
    return _version(content)


# --- attention -------------------------------------------------------------------
# sessions/<name>/attention.json holds the user's actions on a session's attention and the workflow
# milestones the status hub saw (runtime/attention.py says what each field means). It lives on the
# gateway only: a remote helper never reads or writes it.

ATTENTION_DEFAULTS = {"rev": 0, "workflow": None, "dismissed": [], "snooze": None, "seen": None, "marks": {}}


def attention_path(name):
    return os.path.join(session_dir(name), "attention.json")


def read_attention(name):
    """NAME's attention record, with defaults for what it lacks (and for a file that is unreadable)."""
    try:
        stored = json.loads(_read(attention_path(name)) or "{}")
    except ValueError:
        stored = {}
    stored = stored if isinstance(stored, dict) else {}
    return {**ATTENTION_DEFAULTS, **{k: v for k, v in stored.items() if k in ATTENTION_DEFAULTS}}


def update_attention(name, change, base_rev=None, create=True):
    """Apply CHANGE (record -> new record, or None for no change) under the session lock and bump rev.
    With BASE_REV, refuse (AttentionConflict) when the record moved on since the caller read it.
    With CREATE False a session folder that is gone stays gone: FileNotFoundError."""
    with _locked(name, create):
        record = read_attention(name)
        if base_rev is not None and int(base_rev) != record["rev"]:
            raise AttentionConflict(record)
        new = change(record)
        if new is None or new == record:
            return record
        new = {**new, "rev": record["rev"] + 1}
        _atomic_write(attention_path(name), json.dumps(new, sort_keys=True) + "\n")
        return new


def mark_attention(name, marks):
    """Record workflow MARKS ({milestone: at}) the session reached; unchanged marks write nothing."""
    def change(record):
        fresh = {k: v for k, v in marks.items() if record["marks"].get(k) != v}
        return {**record, "marks": {**record["marks"], **fresh}} if fresh else None
    return update_attention(name, change)


def append_notes(name, text):
    with _locked(name):
        current, _ = read_notes(name)
        if current and not current.endswith("\n"):
            current += "\n"
        if not text.endswith("\n"):
            text += "\n"
        new = current + text
        _atomic_write(notes_path(name), new)
    return _version(new)


# --- agent status: sessions/<name>/agents/<pane>.json ----------------------
# Written by devbox-status from Claude Code / Codex hooks (one file per zellij
# pane), read by the dashboard for the favicon/title/notifications.

AGENTS = ("claude", "codex")
# What spawn.json and resume.json record of a provider session: references and URLs, never a key.
PROVIDER_KEYS = ("provider", "base_url", "key_ref", "small_model")
LAUNCH_KEYS = ("agent", "model", "effort")
PANE_RE = re.compile(r"^[0-9]{1,6}$")
# Most urgent first; an acked "done" counts as idle.
STATE_PRIORITY = {"waiting": 4, "working": 3, "done": 2, "unavailable": 1, "idle": 0}
_EVENT_STATES = {
    "SessionStart": "idle",
    "Interrupt": "idle",
    "UserPromptSubmit": "working",
    "PreToolUse": "working",
    # PostToolUse is what moves a pane from waiting back to working once
    # a permission prompt is answered and the tool actually runs.
    "PostToolUse": "working",
    # A failed tool also answers its permission prompt; the agent carries on.
    "PostToolUseFailure": "working",
    # Auto mode refused the call; the agent carries on.
    "PermissionDenied": "working",
    "PermissionRequest": "waiting",
    "Stop": "done",
    # Claude sends this instead of Stop when the turn ends on an API error.
    "StopFailure": "done",
    "SessionEnd": "end",
}
_WAITING_NOTIFICATIONS = ("permission_prompt", "elicitation_dialog")


def event_state(payload):
    """Hook payload -> idle/working/waiting/done, "end" (drop the pane), or
    None for events that say nothing about status (e.g. idle_prompt)."""
    event = payload.get("hook_event_name") if isinstance(payload, dict) else None
    if event == "Notification":
        return "waiting" if payload.get("notification_type") in _WAITING_NOTIFICATIONS else None
    return _EVENT_STATES.get(event)


def _agents_dir(name):
    return os.path.join(session_dir(name), "agents")


def attached_pane(session_id):
    """(zellij session, pane) of the newest `claude attach <id>` client for
    this Claude session, else None.

    A background job's own environment is from wherever it was launched; the
    pane the user is actually watching it from is the attach client's. The
    client's <id> is a prefix of the full session id (8+ chars)."""
    if not session_id:
        return None
    best = None
    try:
        pids = proc_info.pids()
    except OSError:
        return None
    for pid in pids:
        try:
            argv = proc_info.argv(pid)
            if not argv or "claude" not in os.path.basename(argv[0]) or "attach" not in argv:
                continue
            ident = next((a for a in argv[argv.index("attach") + 1:] if a and not a.startswith("-")), "")
            if len(ident) < 8 or not session_id.startswith(ident):
                continue
            env = proc_info.environ(pid)
            session, pane = env.get("ZELLIJ_SESSION_NAME"), env.get("ZELLIJ_PANE_ID")
            if not (valid_name(session) and pane and PANE_RE.match(pane)):
                continue
            started = proc_info.start(pid)
            if started is None:
                continue
            start = started[0]
        except (OSError, ValueError, IndexError):
            continue
        if best is None or start > best[0]:
            best = (start, session, pane)
    return best[1:] if best else None


def _is_pane_record(filename):
    """agents/<pane>.json: a pane's status (not its .prompt.json, .tool.json, .signals.json or .seq)."""
    return filename.endswith(".json") and bool(PANE_RE.match(filename[:-len(".json")]))


def reported_panes(name):
    """Panes with a status record, i.e. whose agent has run at least one hook."""
    try:
        return sorted(f[:-len(".json")] for f in os.listdir(_agents_dir(name)) if _is_pane_record(f))
    except FileNotFoundError:
        return []


def _drop_elsewhere(agent_session, keep_path):
    """An agent session lives in one pane: remove its entries anywhere else
    (a background job re-attached from a different pane)."""
    root = sessions_root()
    try:
        names = os.listdir(root)
    except FileNotFoundError:
        return
    for name in names:
        adir = os.path.join(root, name, "agents")
        if not valid_name(name) or not os.path.isdir(adir):
            continue
        for f in os.listdir(adir):
            path = os.path.join(adir, f)
            if path == keep_path or not _is_pane_record(f):
                continue
            try:
                entry = json.loads(_read(path))
            except ValueError:
                continue
            if entry.get("session_id") == agent_session:
                for stale in (path, path[:-len(".json")] + ".prompt.json", path[:-len(".json")] + ".tool.json"):
                    with contextlib.suppress(FileNotFoundError):
                        os.unlink(stale)


def _pid_alive(pid):
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def record_agent_event(name, pane, agent, payload, pid):
    """Record one hook event of the agent in PANE. A killed agent's last hook runs after the kill archived the
    session folder, so a hook never makes that folder (the gateway does, at session start): FileNotFoundError."""
    if not PANE_RE.match(str(pane)):
        raise ValueError("invalid pane id: %r" % (pane,))
    if agent not in AGENTS:
        raise ValueError("unknown agent: %r" % (agent,))
    state = event_state(payload)
    if state is None:
        return
    with _locked(name, create=False):
        adir = _agents_dir(name)
        path = os.path.join(adir, "%s.json" % pane)
        now = time.time()
        _atomic_write(os.path.join(session_dir(name), "activity.json"), json.dumps({"at": now}) + "\n")
        _ensure_agents_dir(adir)
        _update_prompt_safely(name, str(pane), agent, payload)
        if state == "end":
            with contextlib.suppress(FileNotFoundError):
                os.unlink(path)
            return
        prev = json.loads(_read(path) or "{}")
        same = prev.get("state") == state and prev.get("agent") == agent
        entry = {
            "agent": agent,
            "state": state,
            "since": prev.get("since", now) if same else now,
            "pid": int(pid),
            "pid_start": agent_process.identity(pid),
            "source": "hook",
            "acked": prev.get("acked", False) if same else False,
            "session_id": payload.get("session_id", ""),
            "updated_at": now,
            "cwd": payload.get("cwd", "") if isinstance(payload.get("cwd", ""), str) else "",
            "transcript_path": payload.get("transcript_path", "") if isinstance(payload.get("transcript_path", ""), str) else "",
            "version": _harness_version(prev, agent, payload),
        }
        _atomic_write(path, json.dumps(entry) + "\n")
        _write_resume(name, entry, payload)
    if entry["session_id"]:
        _drop_elsewhere(entry["session_id"], path)


def _ensure_agents_dir(adir):
    """Make ADIR in its session folder. The caller's lock does not stop a kill from archiving that folder,
    so this never makes the folder itself: FileNotFoundError."""
    if not os.path.isdir(adir):
        with contextlib.suppress(FileExistsError):
            os.mkdir(adir)
        _hand_to_owner(adir)


def _harness_version(prev, agent, payload):
    """The agent's version, read from its transcript once per conversation (see hook_signals)."""
    if prev.get("version") and prev.get("session_id") == payload.get("session_id"):
        return prev["version"]
    return hook_signals.harness_version(agent, payload.get("transcript_path"))


# --- progress signals: sessions/<name>/agents/<pane>.signals.json ----------
# Subagents, compactions, tool failures, commit and PR checkpoints, todo counts
# and the agent's last words, for progress and graph views. The fields and
# their caps are in hook_signals.

def record_hook_signal(name, pane, agent, payload):
    """Keep PANE's signals in step with one hook event. A session folder that is gone stays gone:
    FileNotFoundError."""
    if agent not in AGENTS:
        raise ValueError("unknown agent: %r" % (agent,))
    path = _pane_file(name, pane, ".signals.json")
    with _locked(name, create=False):
        if payload.get("hook_event_name") == "SessionEnd":
            with contextlib.suppress(FileNotFoundError):
                os.unlink(path)
            return
        signals = hook_signals.update(_load(path, {}), payload, time.time())
        if signals is not None:
            _ensure_agents_dir(_agents_dir(name))
            _atomic_write(path, json.dumps(signals) + "\n")


# --- pending prompts: sessions/<name>/agents/<pane>.prompt.json -------------
# What a waiting pane waits for (a question, a plan, a permission, folder
# trust), so the dashboard can show and answer it. The hook writes it on
# PermissionRequest and removes it on the event that resolves it. Next to it:
# <pane>.seq, a counter that makes every prompt id new, and <pane>.tool.json,
# the tools started since the last PostToolUse (PermissionRequest doesn't name
# its tool_use_id, so it comes from the matching PreToolUse).

PROMPT_TYPES = ("question", "plan", "permission", "trust", "input")
CONTEXT_MAX = 2048
PLAN_MAX = 65536
INPUT_PREVIEW_MAX = 4096
STRING_MAX = 2048
TRANSCRIPT_TAIL = 262144
_RECENT_TOOLS = 8
_PROMPT_CLEARING = ("UserPromptSubmit", "Stop", "StopFailure", "SessionEnd", "Interrupt", "SessionStart")


def _pane_file(name, pane, suffix):
    if not PANE_RE.match(str(pane)):
        raise ValueError("invalid pane id: %r" % (pane,))
    return os.path.join(_agents_dir(name), "%s%s" % (pane, suffix))


def _load(path, default):
    try:
        value = json.loads(_read(path) or "null")
    except ValueError:
        return default
    return value if isinstance(value, type(default)) else default


def read_prompt(name, pane):
    """PANE's pending prompt record, or None. An `answering` claim whose lease ran
    out reads as `pending` again, so a lost answer doesn't hide the prompt."""
    record = _load(_pane_file(name, pane, ".prompt.json"), {})
    if not record.get("id"):
        return None
    if record.get("status") == "answering" and record.get("lease_until", 0) < time.time():
        record["status"] = "pending"
        record.pop("lease_until", None)
    return record


def _next_prompt_id(name, pane):
    path = _pane_file(name, pane, ".seq")
    try:
        seq = int(_read(path).strip() or 0) + 1
    except ValueError:
        seq = 1
    _atomic_write(path, "%d\n" % seq)
    return "%s-%d" % (pane, seq)


def _write_prompt_locked(name, pane, agent, kind, fields):
    record = {"id": _next_prompt_id(name, pane), "agent": agent, "type": kind, "created_at": time.time(),
              "agent_session_id": "", "tool_use_id": "", "source": "hook", "status": "pending",
              "template": prompt_templates.TEMPLATES.get(agent, ""),
              "choices": prompt_templates.choices(agent, kind), **fields}
    _atomic_write(_pane_file(name, pane, ".prompt.json"), json.dumps(record) + "\n")
    return record


def write_prompt(name, pane, agent, kind, create=True, **fields):
    """Record a prompt seen without a hook (folder trust on screen, the Codex daemon). With CREATE False a
    session folder that is gone stays gone: FileNotFoundError."""
    if kind not in PROMPT_TYPES or agent not in AGENTS:
        raise ValueError("invalid prompt %s/%s" % (agent, kind))
    with _locked(name, create):
        _ensure_agents_dir(_agents_dir(name))
        return _write_prompt_locked(name, str(pane), agent, kind, fields)


def clear_prompt(name, pane, prompt_id=None, create=True):
    """Remove PANE's prompt (only if its id is PROMPT_ID, when given); True if removed. With CREATE False a
    session folder that is gone stays gone: FileNotFoundError."""
    with _locked(name, create):
        return _clear_prompt_locked(name, str(pane), prompt_id)


def _clear_prompt_locked(name, pane, prompt_id=None):
    path = _pane_file(name, pane, ".prompt.json")
    if prompt_id is not None and _load(path, {}).get("id") != prompt_id:
        return False
    try:
        os.unlink(path)
    except FileNotFoundError:
        return False
    return True


# An answer claims its prompt for this long, renewed before each step; the
# record goes back to pending if neither a hook nor the answer touches it.
ANSWER_LEASE = 10


def claim_prompt(name, pane, prompt_id, lease=ANSWER_LEASE):
    """Claim PANE's prompt PROMPT_ID for one answer: ("claimed" | "stale" | "busy", record).

    stale: there is no prompt or it has another id (the record is the current one or None).
    busy: another answer holds the claim and its lease hasn't run out."""
    with _locked(name):
        record = read_prompt(name, str(pane))
        if not record or record["id"] != prompt_id:
            return "stale", record
        if record.get("status") == "answering":
            return "busy", record
        record.update(status="answering", lease_until=time.time() + lease)
        _atomic_write(_pane_file(name, pane, ".prompt.json"), json.dumps(record) + "\n")
        return "claimed", record


def renew_claim(name, pane, prompt_id, lease=ANSWER_LEASE):
    """Extend the claim on PROMPT_ID; False when the record moved on meanwhile."""
    with _locked(name):
        record = _load(_pane_file(name, pane, ".prompt.json"), {})
        if record.get("id") != prompt_id or record.get("status") != "answering":
            return False
        record["lease_until"] = time.time() + lease
        _atomic_write(_pane_file(name, pane, ".prompt.json"), json.dumps(record) + "\n")
        return True


def release_claim(name, pane, prompt_id):
    """Put PROMPT_ID back to pending (an answer that typed nothing, or stopped part way)."""
    with _locked(name):
        record = _load(_pane_file(name, pane, ".prompt.json"), {})
        if record.get("id") != prompt_id:
            return False
        record["status"] = "pending"
        record.pop("lease_until", None)
        _atomic_write(_pane_file(name, pane, ".prompt.json"), json.dumps(record) + "\n")
        return True


def _cap(text, limit):
    """TEXT cut to at most LIMIT UTF-8 bytes, never mid-character."""
    text = text if isinstance(text, str) else ""
    raw = text.encode()
    return text if len(raw) <= limit else raw[:limit].decode(errors="ignore") + "…"


def _cap_strings(value, limit=STRING_MAX):
    if isinstance(value, str):
        return _cap(value, limit)
    if isinstance(value, list):
        return [_cap_strings(v, limit) for v in value]
    if isinstance(value, dict):
        return {str(k): _cap_strings(v, limit) for k, v in value.items()}
    return value


def _input_preview(tool_input):
    """The tool input with long strings cut, or a cut JSON string when it's still big."""
    preview = _cap_strings(tool_input if isinstance(tool_input, dict) else {}, INPUT_PREVIEW_MAX)
    text = json.dumps(preview)
    return preview if len(text) <= INPUT_PREVIEW_MAX else {"preview": _cap(text, INPUT_PREVIEW_MAX)}


def _input_sig(tool_input):
    return hashlib.sha256(json.dumps(tool_input, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _summary(tool, tool_input):
    for key in ("description", "file_path", "command", "url", "query"):
        if isinstance(tool_input.get(key), str) and tool_input[key]:
            return _cap(tool_input[key].strip().splitlines()[0] if tool_input[key].strip() else tool, 200)
    return tool


def _transcript_context(path):
    """The agent's last assistant text in the current turn, from its transcript.

    Best effort: the transcript is the agent's own format (Claude's JSONL entries,
    Codex's response_item lines); anything unreadable gives ""."""
    for entry in _transcript_tail(path):
        role, content = _transcript_message(entry)
        texts = _message_texts(content)
        if role == "assistant" and any(t.strip() for t in texts):
            return _cap("\n\n".join(t.strip() for t in texts if t.strip()), CONTEXT_MAX)
        if role == "user" and (isinstance(content, str) or texts):
            return ""  # reached the user's own message: nothing said in this turn
    return ""


def _transcript_tail(path):
    """The transcript's entries from the newest back, within TRANSCRIPT_TAIL bytes."""
    if not isinstance(path, str) or not os.path.isabs(path):
        return
    try:
        with open(path, "rb") as f:
            size = f.seek(0, os.SEEK_END)
            f.seek(max(0, size - TRANSCRIPT_TAIL))
            lines = f.read().split(b"\n")
    except OSError:
        return
    if size > TRANSCRIPT_TAIL:
        lines = lines[1:]  # the first line was cut by the seek
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            yield entry


def _message_texts(content):
    if not isinstance(content, list):
        return []
    return [c.get("text", "") for c in content if isinstance(c, dict)
            and c.get("type") in ("text", "output_text", "input_text")]


def _interrupted(path):
    """True when the transcript's last message is Claude's "[Request interrupted by
    user" marker. Esc fires no hook, so nothing else says the turn ended."""
    for entry in _transcript_tail(path):
        role, content = _transcript_message(entry)
        if role not in ("user", "assistant"):
            continue
        texts = [content] if isinstance(content, str) else _message_texts(content)
        return role == "user" and any(t.startswith("[Request interrupted by user") for t in texts)
    return False


def _transcript_message(entry):
    if entry.get("type") in ("assistant", "user") and isinstance(entry.get("message"), dict):
        return entry["type"], entry["message"].get("content")
    payload = entry.get("payload")
    if entry.get("type") == "response_item" and isinstance(payload, dict) and payload.get("type") == "message":
        return payload.get("role"), payload.get("content")
    return None, None


def _list(value):
    return value if isinstance(value, list) else []


def _prompt_fields(agent, tool, tool_input, payload):
    """(type, fields) of the record for a permission dialog on TOOL."""
    if agent == "claude" and tool == "AskUserQuestion":
        questions = [{"question": q.get("question", ""), "header": q.get("header", ""),
                      "multiSelect": bool(q.get("multiSelect")),
                      "options": [{"label": o.get("label", ""), "description": o.get("description", "")}
                                  for o in _list(q.get("options")) if isinstance(o, dict)]}
                     for q in _list(tool_input.get("questions")) if isinstance(q, dict)]
        return "question", {"question": {"questions": _cap_strings(questions)}}
    if agent == "claude" and tool == "ExitPlanMode":
        return "plan", {"plan": {"text": _cap(tool_input.get("plan", ""), PLAN_MAX),
                                 "path": _cap(tool_input.get("planFilePath", ""), 4096)}}
    suggestions = payload.get("permission_suggestions")
    return "permission", {"permission": {
        "tool": _cap(tool, 200), "summary": _summary(tool, tool_input), "input": _input_preview(tool_input),
        "suggestions": _cap_strings(suggestions[:8]) if isinstance(suggestions, list) else []}}


def _update_prompt_safely(name, pane, agent, payload):
    """Prompt capture is extra: a failure in it never costs the pane its state update."""
    try:
        _update_prompt(name, pane, agent, payload)
    except Exception:
        if os.environ.get("DEVBOX_STATUS_DEBUG"):
            traceback.print_exc()


def _update_prompt(name, pane, agent, payload):
    """Keep PANE's prompt record in step with one hook event; caller holds the lock."""
    event = payload.get("hook_event_name")
    tools_path = _pane_file(name, pane, ".tool.json")
    tools = _load(tools_path, [])
    tool, tool_input = _text(payload.get("tool_name")), payload.get("tool_input")
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    if event == "PreToolUse":
        tools = (tools + [{"id": _text(payload.get("tool_use_id")), "name": tool,
                           "sig": _input_sig(tool_input)}])[-_RECENT_TOOLS:]
        _atomic_write(tools_path, json.dumps(tools) + "\n")
        _clear_prompt_locked(name, pane)
    elif event in ("PostToolUse", "PostToolUseFailure", "PermissionDenied"):
        done = _text(payload.get("tool_use_id"))
        _atomic_write(tools_path, json.dumps([t for t in tools if t.get("id") != done]) + "\n")
        current = _load(_pane_file(name, pane, ".prompt.json"), {})
        if current and current.get("tool_use_id") in ("", done):
            _clear_prompt_locked(name, pane)
    elif event in _PROMPT_CLEARING:
        _clear_prompt_locked(name, pane)
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tools_path)
    elif event == "PermissionRequest" or (
            event == "Notification" and payload.get("notification_type") == "permission_prompt"):
        current = _load(_pane_file(name, pane, ".prompt.json"), {})
        if event == "Notification":
            # A dialog with no PermissionRequest before it: describe the newest tool.
            if current or not tools:
                return
            match = tools[-1]
        else:
            sig = _input_sig(tool_input)
            same = [t for t in tools if t.get("name") == tool]
            match = next((t for t in reversed(same) if t.get("sig") == sig), same[-1] if same else {})
            if current and current.get("tool_use_id") and current["tool_use_id"] == match.get("id"):
                return  # the same dialog reported twice
        if event == "Notification":
            tool = match.get("name", "")
        kind, fields = _prompt_fields(agent, tool, tool_input, payload)
        context = _transcript_context(payload.get("transcript_path"))
        _write_prompt_locked(name, pane, agent, kind, {
            **fields, "agent_session_id": _text(payload.get("session_id")),
            "tool_use_id": _text(match.get("id")), **({"context": context} if context else {})})


def _text(value):
    return value if isinstance(value, str) else ""


def _write_resume(name, entry, payload):
    """Remember the conversation to offer on Reconnect; caller holds the lock.

    Unlike the pane records this is never pruned with the agent's PID. A session
    spawned with an agent only remembers that agent (spawn.json); any other session
    remembers whichever agent spoke last.
    """
    if not entry["session_id"]:
        return
    spawned = json.loads(_read(os.path.join(session_dir(name), "spawn.json")) or "{}")
    if spawned.get("agent") and spawned["agent"] != entry["agent"]:
        return
    _atomic_write(os.path.join(session_dir(name), "resume.json"), json.dumps({
        "agent": entry["agent"], "session_id": entry["session_id"],
        "model": _text(spawned.get("model")) or _text(payload.get("model")),
        "effort": _text(spawned.get("effort")), "autocompact": spawned.get("autocompact"),
        "permission_mode": _resume_permission_mode(name, entry, payload, spawned),
        **{k: _text(spawned.get(k)) for k in PROVIDER_KEYS},
        "cwd": entry["cwd"], "updated_at": entry["updated_at"]}) + "\n")


def _resume_permission_mode(name, entry, payload, spawned):
    """The mode this conversation was last seen in. Not every report names one (the
    SessionStart Claude sends on resume doesn't), so an unnamed mode keeps the
    remembered one, and the mode it was spawned with only counts until then."""
    return (_text(payload.get("permission_mode"))
            or _remembered_permission_mode(name, entry)
            or _text(spawned.get("permission_mode")))


def _remembered_permission_mode(name, entry):
    """The recorded mode, if the record is for the same conversation as ENTRY."""
    resume = read_resume(name) or {}
    same = (resume.get("agent"), resume.get("session_id")) == (entry["agent"], entry["session_id"])
    return _text(resume.get("permission_mode")) if same else ""


def write_spawn(name, spec):
    """Record what spawn launched so hooks know which agent is the session's primary one."""
    with _locked(name):
        _atomic_write(os.path.join(session_dir(name), "spawn.json"), json.dumps(
            {k: spec.get(k, "") for k in ("agent", "model", "effort", "permission_mode", "autocompact", *PROVIDER_KEYS)}) + "\n")


def read_spawn(name):
    """What spawn recorded for the session (see write_spawn); {} for one that was not spawned."""
    try:
        spawned = json.loads(_read(os.path.join(session_dir(name), "spawn.json")) or "{}")
    except ValueError:
        return {}
    return spawned if isinstance(spawned, dict) else {}


def write_launch(name, spec):
    """Record on the gateway which agent, model and effort a session was spawned with. A remote session's
    spawn.json and resume.json are only on its target, so the stats would not know them."""
    with _locked(name):
        _atomic_write(os.path.join(session_dir(name), "launch.json"),
                      json.dumps({k: _text(spec.get(k)) for k in LAUNCH_KEYS}) + "\n")


def read_launch(folder):
    """{agent, model, effort} of the session in FOLDER, live or archived, each "" when nothing recorded it. What
    the hooks saw (resume.json) goes before what the spawn asked for."""
    records = [_load(os.path.join(folder, f), {}) for f in ("resume.json", "launch.json", "spawn.json")]
    return {k: next((r[k] for r in records if _text(r.get(k))), "") for k in LAUNCH_KEYS}


def write_panes(name, spec):
    """Record the pane layout the session was created with, so resume and restore rebuild it. Apart from
    spawn.json, whose presence means the session was spawned with an agent."""
    with _locked(name):
        _atomic_write(os.path.join(session_dir(name), "panes.json"), json.dumps(spec) + "\n")


def read_panes(name):
    """The layout write_panes recorded, or None for a session without a usable one."""
    try:
        return pane_layouts.parse_spec(json.loads(_read(os.path.join(session_dir(name), "panes.json")) or "null"))
    except ValueError:
        return None


def read_resume(name):
    """The remembered conversation (dict with a session_id), or None."""
    try:
        resume = json.loads(_read(os.path.join(session_dir(name), "resume.json")) or "{}")
    except ValueError:
        return None
    if isinstance(resume, dict) and resume.get("agent") in AGENTS and _text(resume.get("session_id")):
        return resume
    return None


def _drop_dead_agents(name, files):
    """Remove the pane records FILES, whose agents are gone, with what else was kept for those panes.
    A kill ends the agents just before it archives the folder, so the folder may be gone by now."""
    with contextlib.suppress(FileNotFoundError), _locked(name, create=False):
        for f in files:
            for stale in (f, *(f[:-len(".json")] + suffix for suffix in (".prompt.json", ".tool.json", ".signals.json"))):
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(os.path.join(_agents_dir(name), stale))


def _record_daemon_agent(name, entry, previous, waiting_on, create):
    """Keep what the Codex daemon says of one pane: ENTRY when it differs from PREVIOUS, and the prompt it is
    WAITING_ON. With CREATE False nothing is kept for a session that has no folder."""
    try:
        if entry != previous:
            _save_daemon_agent(name, entry, create)
        _sync_daemon_prompt(name, entry["pane"], waiting_on, entry["session_id"], create)
    except FileNotFoundError:
        if create:
            raise


def _save_daemon_agent(name, entry, create):
    """Keep ENTRY, what the Codex daemon says of its pane, as that pane's record."""
    with _locked(name, create):
        adir = _agents_dir(name)
        _ensure_agents_dir(adir)
        _atomic_write(os.path.join(adir, entry["pane"] + ".json"), json.dumps(entry) + "\n")
        _write_resume(name, entry, {})


def session_status(name, discovered=None, create=True):
    """{state, agents}: agents sorted by pane, dead agent processes dropped.

    DISCOVERED is agent_process.processes() when the caller already walked /proc
    (the status hub does once per second for every session). What the Codex daemon says
    is recorded in the session folder; with CREATE False only if there is one, since the
    session may have ended meanwhile."""
    adir = _agents_dir(name)
    try:
        files = sorted(f for f in os.listdir(adir) if _is_pane_record(f))
    except FileNotFoundError:
        files = []
    agents, dead = [], []
    for f in files:
        try:
            entry = json.loads(_read(os.path.join(adir, f)))
        except ValueError:
            continue
        if (not _pid_alive(entry.get("pid", 0)) or
                (entry.get("pid_start") is not None and
                 agent_process.identity(entry["pid"]) != entry["pid_start"])):
            dead.append(f)
            continue
        entry["pane"] = f[:-len(".json")]
        if entry.get("agent") == "claude" and entry.get("state") == "working" and _interrupted(entry.get("transcript_path")):
            entry["state"] = "idle"
        agents.append(entry)
    if dead:
        _drop_dead_agents(name, dead)
    if discovered is None:
        discovered = agent_process.processes()
    records = codex_daemon.threads() if any(p["agent"] == "codex" and p["session"] == name for p in discovered) else []
    for process in discovered:
        if process["session"] != name or process["agent"] != "codex":
            continue
        thread = codex_daemon.match(process, discovered, records)
        if not thread:
            continue
        previous = next((a for a in agents if a["pane"] == process["pane"] and a["agent"] == "codex"), {})
        state = codex_daemon.state(thread)
        if state == "idle" and previous.get("source") == "daemon" and previous.get("state") in ("working", "waiting", "done"):
            state = "done"
        now = time.time()
        entry = {"agent": "codex", "pane": process["pane"], "state": state,
                 "pid": process["pid"], "pid_start": process["pid_start"], "session_id": thread["id"],
                 "cwd": process["cwd"], "source": "daemon",
                 "since": previous.get("since", now) if previous.get("state") == state else now,
                 "updated_at": thread.get("updatedAt") or previous.get("updated_at", now),
                 "acked": previous.get("acked", False) if previous.get("state") == state else False}
        _record_daemon_agent(name, entry, previous, codex_daemon.waiting_on(thread), create)
        agents = [a for a in agents if a["pane"] != process["pane"] or a["agent"] != "codex"] + [entry]
    known = {(a["pane"], a["agent"]) for a in agents}
    agents.extend(a for a in agent_process.presence(name, discovered) if (a["pane"], a["agent"]) not in known)
    _attach_prompts(name, agents)
    _attach_signals(name, agents)
    agents.sort(key=lambda a: int(a["pane"]))

    def effective(a):
        return "idle" if a["state"] == "done" and a.get("acked") else a["state"]

    state = max((effective(a) for a in agents), key=STATE_PRIORITY.get, default="idle")
    resume = read_resume(name)
    return {"state": state, "agents": agents,
            **({"resume": {"agent": resume["agent"], "updated_at": resume.get("updated_at")}} if resume else {})}


_heads = {}  # cwd -> (HEAD path, its mtime_ns, branch)


def _head_path(cwd):
    """The HEAD file of the checkout containing CWD (linked worktrees included), or None."""
    path = os.path.abspath(os.path.expanduser(cwd))
    while True:
        dotgit = os.path.join(path, ".git")
        if os.path.isdir(dotgit):
            return os.path.join(dotgit, "HEAD")
        if os.path.isfile(dotgit):
            try:
                marker = _read(dotgit).strip()
            except OSError:
                return None
            if not marker.startswith("gitdir: "):
                return None
            return os.path.join(path, marker[len("gitdir: "):], "HEAD")
        parent = os.path.dirname(path)
        if parent == path:
            return None
        path = parent


def branch(cwd):
    """The branch checked out at CWD, from .git/HEAD: no git process. HEAD is read again
    only when its mtime changes, so calling this every second costs a stat."""
    if not cwd:
        return ""
    cached = _heads.get(cwd)
    head = cached[0] if cached else _head_path(cwd)
    if not head:
        return ""
    try:
        mtime = os.stat(head).st_mtime_ns
    except OSError:
        _heads.pop(cwd, None)
        return ""
    if cached and cached[1] == mtime:
        return cached[2]
    try:
        ref = _read(head).strip()
    except OSError:
        return ""
    name = ref[len("ref: refs/heads/"):] if ref.startswith("ref: refs/heads/") else ""
    _heads[cwd] = (head, mtime, name)
    return name


def session_branch(status, cwd=""):
    """The branch of the lowest pane whose cwd is a checkout, else of CWD."""
    for agent in status.get("agents", []):
        found = branch(agent.get("cwd", ""))
        if found:
            return found
    return branch(cwd)


def _sync_daemon_prompt(name, pane, waiting_on, thread_id, create):
    """Codex's daemon says the thread waits on an approval or on input: keep a typed
    record when no hook wrote one, and drop it once the daemon stops waiting."""
    current = read_prompt(name, pane)
    if waiting_on and not current:
        write_prompt(name, pane, "codex", waiting_on, create=create, source="daemon", agent_session_id=thread_id)
    elif not waiting_on and current and current.get("source") == "daemon":
        clear_prompt(name, pane, current["id"], create=create)


def _attach_signals(name, agents):
    """Put each pane's signals (hook_signals) on its agent entry, when they belong to the
    conversation that agent is in now."""
    for agent in agents:
        if not PANE_RE.match(str(agent.get("pane"))):
            continue
        signals = _load(_pane_file(name, agent["pane"], ".signals.json"), {})
        if signals and signals.get("session_id") == agent.get("session_id"):
            agent["signals"] = signals


def _attach_prompts(name, agents):
    """Put each pane's prompt record on its agent entry. A record seen on screen
    (folder trust) may come before the agent's first hook; it gets an entry of its own."""
    try:
        panes = sorted(f[:-len(".prompt.json")] for f in os.listdir(_agents_dir(name)) if f.endswith(".prompt.json"))
    except FileNotFoundError:
        return
    for pane in panes:
        if not PANE_RE.match(pane):
            continue
        record = read_prompt(name, pane)
        if not record:
            continue
        owner = next((a for a in agents if a["pane"] == pane and a["agent"] == record.get("agent")), None)
        if owner is None and record.get("source") == "screen":
            owner = {"agent": record.get("agent"), "pane": pane, "state": "waiting", "source": "screen",
                     "since": record.get("created_at", 0), "acked": False}
            agents.append(owner)
        if owner is None:
            continue  # its agent is gone; the next hook in this pane replaces it
        owner["prompt"] = record
        if record.get("source") == "screen":
            owner["state"] = "waiting"


def ack_done(name):
    """Mark every pane's "done" as seen (the tab was viewed)."""
    adir = _agents_dir(name)
    if not os.path.isdir(adir):
        return
    with _locked(name):
        for f in os.listdir(adir):
            if not _is_pane_record(f):
                continue
            path = os.path.join(adir, f)
            try:
                entry = json.loads(_read(path))
            except ValueError:
                continue
            if entry.get("state") == "done" and not entry.get("acked"):
                entry["acked"] = True
                _atomic_write(path, json.dumps(entry) + "\n")


# --- typing into a pane -------------------------------------------------------
# Three things type into an agent's pane: a prompt answer, a message nudge and the
# user in a writable terminal. Answers and nudges serialize on typing_lock, so a
# nudge never lands between a digit and its Enter. The user-typing lease
# (sessions/<name>/typing.json) marks a session the user is typing into: while it
# is held, nudges wait and answers are refused as busy. The page takes it on a key
# or a tap in the terminal and drops it after a short idle or on blur. Each tab is
# its own holder, and any number may hold it at once: it only says "someone is
# typing", never who may.

TYPING_LEASE = 15  # seconds; a typing page renews at most every 5 and releases after 10 idle


@contextlib.contextmanager
def typing_lock(name):
    """Held while keys are typed into NAME's panes. Separate from the session lock,
    so hooks are never held up by a slow terminal. A session folder that is gone stays gone: FileNotFoundError."""
    lock = os.path.join(session_dir(name), ".typing.lock")
    with open(lock, "a") as f:
        _hand_to_owner(lock)
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _typing_path(name):
    return os.path.join(session_dir(name), "typing.json")


def _live_holders(name):
    """{holder: until} for the live holders of NAME's lease. Reads the older
    single-holder file ({"holder", "until"}) too."""
    lease = _load(_typing_path(name), {})
    if not isinstance(lease, dict):
        return {}
    holders = lease.get("holders")
    if not isinstance(holders, dict):
        holders = {lease["holder"]: lease.get("until", 0)} if isinstance(lease.get("holder"), str) else {}
    now = time.time()
    return {h: until for h, until in holders.items()
            if isinstance(until, (int, float)) and not isinstance(until, bool) and until > now}


def _write_holders(name, holders):
    if holders:
        _atomic_write(_typing_path(name), json.dumps({"holders": holders}) + "\n")
    else:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(_typing_path(name))


def _check_holder(holder):
    if not isinstance(holder, str) or not 1 <= len(holder) <= 128:
        raise ValueError("holder must be a string of 1-128 characters")


def _holders_read(name):
    """_live_holders under the lock for a read-only caller. The status hub asks for every session in its
    snapshot, so one killed meanwhile must not get its folder back; it has no holders."""
    try:
        with _locked(name, create=False):
            return _live_holders(name)
    except FileNotFoundError:
        return {}


def typing_held(name):
    """The longest-lived live user-typing lease on NAME ({"holder", "until"}), or None."""
    holders = _holders_read(name)
    if not holders:
        return None
    holder = max(holders, key=holders.get)
    return {"holder": holder, "until": holders[holder]}


def typing_holders(name):
    """The ids of everyone typing into NAME now, sorted."""
    return sorted(_holders_read(name))


def take_typing(name, holder, ttl=TYPING_LEASE):
    """Take or renew HOLDER's user-typing lease, an id the page picks per tab. Never
    refused: others typing too only keeps the session held. Returns HOLDER's lease.
    A session folder that is gone stays gone: FileNotFoundError."""
    _check_holder(holder)
    with _locked(name, create=False):
        holders = _live_holders(name)
        holders[holder] = time.time() + ttl
        _write_holders(name, holders)
        return {"holder": holder, "until": holders[holder]}


def set_typing(name, lease):
    """Mirror a gateway's user-typing lease into this store, for a remote helper whose
    nudges must wait too. LEASE is {"holder", "ttl"} (seconds left, so clock skew
    between the two hosts does not matter), or None to clear it."""
    with _locked(name):
        holder = lease.get("holder") if isinstance(lease, dict) else None
        ttl = lease.get("ttl") if isinstance(lease, dict) else None
        if (isinstance(holder, str) and 1 <= len(holder) <= 128
                and isinstance(ttl, (int, float)) and not isinstance(ttl, bool) and ttl > 0):
            _write_holders(name, {holder: time.time() + min(ttl, TYPING_LEASE)})
        else:
            _write_holders(name, {})


def release_typing(name, holder):
    """End HOLDER's lease; True if it held one. Other holders keep theirs. An ended session has no lease to
    end, and its folder stays gone."""
    try:
        with _locked(name, create=False):
            holders = _live_holders(name)
            if holder not in holders:
                return False
            del holders[holder]
            _write_holders(name, holders)
            return True
    except FileNotFoundError:
        return False
