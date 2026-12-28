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


def _load(path, default):
    try:
        value = json.loads(_read(path) or "null")
    except ValueError:
        return default
    return value if isinstance(value, type(default)) else default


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


LAUNCH_KEYS = ("agent", "model", "effort")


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
