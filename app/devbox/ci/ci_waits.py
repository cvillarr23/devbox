"""CI waits an agent handed to devbox: `devbox wait-ci` stores one, the PR watcher ends it.

A wait names a session, its pane and a PR ("owner/repo#N") or a commit ("owner/repo@REV": a SHA, branch or tag,
pinned to its commit when first seen, such as the main build after a merge). The watcher polls what is waited on
fast while any wait is pending (pr_watcher.wait_cycle) and, when the commit's CI finishes or a check fails, sends
that pane one `github` message and drops the wait. The agent ends its turn instead of polling GitHub.

Every function here reads and writes the file without awaiting, so the runtime's event loop never interleaves
two of them. A wait has an id: the watcher updates or ends a wait only while the stored one still has that id,
so a cancel or a restart during its fetches wins.
"""
import json
import re
import time
import uuid
from pathlib import Path

from devbox.store import devbox_store as store

DEFAULT_TIMEOUT = 2 * 3600
MAX_TIMEOUT = 24 * 3600
NO_CHECKS_GRACE = 5 * 60  # a commit with no checks this long after the wait began has no CI to wait for
REF_RE = re.compile(r"^([\w.-]+/[\w.-]+)#(\d+)$")
URL_RE = re.compile(r"^https://github\.com/([\w.-]+/[\w.-]+)/pull/(\d+)(?:[/?#].*)?$")
NUMBER_RE = re.compile(r"^#?(\d+)$")
COMMIT_RE = re.compile(r"^([\w.-]+/[\w.-]+)@(\S+)$")  # any ref: tags like v1.2.3+build.1, branches like fix#12


def _path():
    return Path(store.state_dir()) / "ci-waits.json"


def _load():
    """{"waits": {session: {key: wait}}, "told": {ref key: {sha, names, at}}, "seen": {ref key: {sha, failed, at}}}.
    SEEN is the watcher's latest reading of each PR's failing checks."""
    try:
        data = json.loads(_path().read_text())
    except (OSError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    return {"waits": data.get("waits") or {}, "told": data.get("told") or {}, "seen": data.get("seen") or {}}


def _save(data):
    waits = {s: w for s, w in data["waits"].items() if w}
    store._atomic_write(str(_path()), json.dumps({"waits": waits, "told": data["told"], "seen": data["seen"]}, sort_keys=True))


def _key(ref):
    """GitHub owner and repository names are case-insensitive; a commit's branch or tag name is not."""
    repo, sep, rev = ref.partition("@")
    return repo.lower() + sep + rev


def is_commit(ref):
    return "@" in ref


def _wait_key(ref, pane):
    """One wait per PR and pane: two agents of a session can wait on the same PR, each to be woken."""
    return "%s|%s" % (_key(ref), pane or "")


def parse_ref(text, known=None):
    """"owner/repo#N" or "owner/repo@REV" from TEXT: those forms, a PR URL, or a bare number in KNOWN's repository
    (KNOWN is the session's own PR ref). Raises ValueError when TEXT names no PR or commit."""
    text = (text or "").strip()
    found = COMMIT_RE.match(text)
    if found:
        return "%s@%s" % found.groups()
    for pattern in (REF_RE, URL_RE):
        found = pattern.match(text)
        if found:
            return "%s#%s" % found.groups()
    found = NUMBER_RE.match(text)
    if found and known:
        return "%s#%s" % (known.rsplit("#", 1)[0], found.group(1))
    if found:
        raise ValueError("this session has no known PR to take the repository from; give owner/repo#%s" % found.group(1))
    raise ValueError("give a PR as owner/repo#N, a PR URL or a number, or a commit as owner/repo@SHA, BRANCH or TAG")


def add(session, ref, timeout=None, pane=None, uid="", now=None):
    """Start (or restart) the wait of SESSION's PANE on REF; returns the stored wait. UID is the session's, so a
    later session that reuses the name does not inherit it."""
    now = now or time.time()
    timeout = DEFAULT_TIMEOUT if timeout is None else min(max(float(timeout), 1), MAX_TIMEOUT)
    data = _load()
    wait = {"id": uuid.uuid4().hex[:12], "ref": ref, "pane": pane, "uid": uid or "", "since": now,
            "deadline": now + timeout, "sha": ""}
    data["waits"].setdefault(session, {})[_wait_key(ref, pane)] = wait
    _save(data)
    return wait


def _matches(wait, ref, pane):
    return (not ref or _key(wait["ref"]) == _key(ref)) and (pane is None or wait.get("pane") == pane)


def cancel(session, ref=None, pane=None):
    """Drop SESSION's waits on REF (all PRs without it) of PANE (all panes without it); returns the refs dropped."""
    data = _load()
    mine = data["waits"].get(session, {})
    keys = [k for k, w in mine.items() if _matches(w, ref, pane)]
    dropped = sorted({mine.pop(k)["ref"] for k in keys})
    if dropped:
        _save(data)
    return dropped


def listing(session):
    """SESSION's pending waits, oldest first."""
    return sorted(_load()["waits"].get(session, {}).values(), key=lambda w: w["since"])


def pending():
    """True while any session waits on CI, so the watcher polls fast."""
    return any(_load()["waits"].values())


def waiting(session, ref):
    """True while any pane of SESSION waits on REF: the wait's message reports failed checks, not the
    watcher's blocker."""
    return any(_key(w["ref"]) == _key(ref) for w in _load()["waits"].get(session, {}).values())


def all_waits():
    """[(session, wait)] for every pending wait."""
    return [(session, wait) for session, waits in _load()["waits"].items() for wait in waits.values()]


def _stored(data, session, wait):
    key = _wait_key(wait["ref"], wait.get("pane"))
    found = data["waits"].get(session, {}).get(key)
    return key if found and found.get("id") == wait.get("id") else None


def current(session, wait):
    """True while WAIT is still the stored registration: not cancelled, restarted or ended meanwhile."""
    return _stored(_load(), session, wait) is not None


def update(session, wait):
    """Store WAIT again (its head commit moved), only while it is still the current registration."""
    data = _load()
    key = _stored(data, session, wait)
    if key:
        data["waits"][session][key] = wait
        _save(data)


def finish(session, wait):
    """Drop WAIT once its message went out, only while it is still the current registration."""
    data = _load()
    key = _stored(data, session, wait)
    if key:
        del data["waits"][session][key]
        _save(data)


def drop_stale(live):
    """Drop the waits of sessions not in LIVE ({session: uid}), and any whose uid is not exactly the live session's
    non-empty one: an earlier session of the same name, or a wait stored with no uid. A live session whose uid is
    None (unreadable just now) keeps its waits for the next cycle."""
    data = _load()
    changed = False
    for session in list(data["waits"]):
        uid = live.get(session)
        if session in live and uid is None:
            continue
        kept = {k: w for k, w in data["waits"][session].items() if uid and w.get("uid") == uid}
        if kept != data["waits"][session]:
            data["waits"][session] = kept
            changed = True
    if changed:
        _save(data)


def drop_session(session):
    """Drop all of SESSION's waits, when the session is killed."""
    data = _load()
    if data["waits"].pop(session, None):
        _save(data)


def owned_by(session, wait, uid):
    """True while WAIT is still SESSION's stored registration and was made by the session whose uid is UID."""
    return bool(uid) and wait.get("uid") == uid and current(session, wait)


def record_outcome(session, wait, text, told=None):
    """Keep the terminal TEXT of WAIT until it is delivered, so a retry sends what was first decided, not a
    recomputed outcome (a rerun may have turned a failure into a pass). TOLD ({ref, sha, names}) is what the
    text reported to the PR's owner, marked told once it is delivered. Returns the wait as stored."""
    wait = {**wait, "outcome": text, "told": told}
    update(session, wait)
    return wait


def mark_told(ref, sha, names, reported_at=None):
    """Record that a wait reported REF's failed checks NAMES at SHA to the PR's owner, so the watcher's own
    pass sends no blocker for them. Only the newest commit per PR is kept. A delivery that was retried after
    the watcher read some of NAMES passing again (a reading after REPORTED_AT, when the text was decided) does
    not record those, so a later failure of them at the same SHA is still news."""
    data = _load()
    seen = data["seen"].get(_key(ref)) or {}
    if reported_at and seen.get("sha") == sha and seen.get("at", 0) > reported_at:
        names = [n for n in names if n in seen["failed"]]
    if not names:
        return
    data["told"][_key(ref)] = {"sha": sha, "names": sorted(names), "at": time.time()}
    _save(data)


def told(ref, sha):
    """The failed checks of REF at SHA a wait already reported to the PR's owner."""
    entry = _load()["told"].get(_key(ref)) or {}
    return entry.get("names", []) if entry.get("sha") == sha else []


def settle_told(ref, sha, failed, seen_at):
    """Note that FAILED is what the watcher read failing on REF at SHA at SEEN_AT. Forget the told checks of REF that are no longer failing at SHA (FAILED: the names failing now, as read at
    SEEN_AT), so a rerun that fails again at the same SHA is news. Drops the entry for another SHA. An entry made
    after SEEN_AT is newer than that reading and stays."""
    data = _load()
    previous = data["seen"].get(_key(ref)) or {}
    if previous.get("at", 0) <= seen_at:
        data["seen"][_key(ref)] = {"sha": sha, "failed": sorted(failed), "at": seen_at}
        _save(data)
    entry = data["told"].get(_key(ref))
    if not entry or entry.get("at", 0) > seen_at:
        return
    names = [n for n in entry["names"] if n in failed] if entry["sha"] == sha else []
    if names == entry["names"]:
        return
    if names:
        entry["names"] = names
    else:
        del data["told"][_key(ref)]
    _save(data)
