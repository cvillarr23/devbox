"""Waits an agent handed to devbox: `devbox wait-ci` and `devbox watch` store one, the PR watcher ends it.

A wait names a session, its pane and a PR ("owner/repo#N") or a commit ("owner/repo@REV": a SHA, branch or tag,
pinned to its commit when first seen, such as the main build after a merge). The watcher polls what is waited on
fast while any wait is pending (pr_watcher.wait_cycle) and, when the commit's CI finishes or a check fails, sends
that pane one `github` message and drops the wait. The agent ends its turn instead of polling GitHub.

A `devbox watch` is a wait with a `watch` kind and an `until`: a PR until it is merged, green or red, a
workflow run ("owner/repo" with a `workflow` and an optional `branch`) until it completes, or a descendant
session (its name, with its `child_uid`) until it finishes, asks or ends. A wait-ci wait has neither field,
which reads as until "ci": the commit's CI finished or a check failed. The runtime's watches module ends the
child watches; the PR watcher ends the rest.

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
SETTLE = 30  # a pass counts once the newest check finished this long ago: checks GitHub has not created yet are unseen
REF_RE = re.compile(r"^([\w.-]+/[\w.-]+)#(\d+)$")
URL_RE = re.compile(r"^https://github\.com/([\w.-]+/[\w.-]+)/pull/(\d+)(?:[/?#].*)?$")
NUMBER_RE = re.compile(r"^#?(\d+)$")
COMMIT_RE = re.compile(r"^([\w.-]+/[\w.-]+)@(\S+)$")  # any ref: tags like v1.2.3+build.1, branches like fix#12
REPO_RE = re.compile(r"^[\w.-]+/[\w.-]+$")
UNTILS = {"pr": ("merged", "green", "red"), "run": ("completed",), "child": ("finished", "asks", "ended")}
GITHUB_KINDS = ("pr", "commit", "run")
CI_REPORTS = ("ci", "red")  # the conditions whose message reports a PR's failed checks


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


def kind(wait):
    """What WAIT watches: "pr", "commit", "run" or "child". A wait-ci wait has no kind stored and is read from its
    ref."""
    return wait.get("watch") or ("commit" if is_commit(wait["ref"]) else "pr")


def message_refs(wait):
    """The `refs` of the message that ends WAIT (messages.envelope): the PR, the pinned run or the child it
    watched. A commit wait has none."""
    watched = kind(wait)
    if watched == "pr":
        return {"pr": wait["ref"]}
    if watched == "run":
        return {"run": wait["run_id"]} if wait.get("run_id") else {}
    if watched == "child":
        return {"children": [wait["ref"]]}
    return {}


def until(wait):
    """The condition that ends WAIT; "ci" for a wait-ci wait."""
    return wait.get("until") or "ci"


def _target_key(wait):
    if kind(wait) == "run":
        return "run:%s:%s:%s" % (wait["ref"].lower(), wait["workflow"], wait.get("branch") or "")
    if kind(wait) == "child":
        return "child:" + wait["ref"]
    return _key(wait["ref"])


def _wait_key(wait):
    """One wait per target, condition and pane: two agents of a session can wait on the same PR, each to be
    woken, and one agent can wait on a PR's CI and on its merge. A wait-ci wait keeps the key it always had."""
    key = "%s|%s" % (_target_key(wait), wait.get("pane") or "")
    return key if until(wait) == "ci" else key + "|" + until(wait)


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


def add(session, ref, timeout=None, pane=None, uid="", now=None, watch=None, until="ci", **fields):
    """Start (or restart) the wait of SESSION's PANE on REF; returns the stored wait. UID is the session's, so a
    later session that reuses the name does not inherit it. A `devbox watch` names its WATCH kind, its UNTIL
    and the FIELDS of its target (a run's workflow and branch)."""
    now = now or time.time()
    timeout = DEFAULT_TIMEOUT if timeout is None else min(max(float(timeout), 1), MAX_TIMEOUT)
    data = _load()
    wait = {"id": uuid.uuid4().hex[:12], "ref": ref, "pane": pane, "uid": uid or "", "since": now,
            "deadline": now + timeout, "sha": ""}
    if watch:
        wait.update(watch=watch, until=until, **fields)
    data["waits"].setdefault(session, {})[_wait_key(wait)] = wait
    _save(data)
    return wait


def _matches(wait, ref, pane):
    return (until(wait) == "ci" and (not ref or _key(wait["ref"]) == _key(ref))
            and (pane is None or wait.get("pane") == pane))


def cancel(session, ref=None, pane=None):
    """Drop SESSION's wait-ci waits on REF (all PRs without it) of PANE (all panes without it); returns the refs
    dropped. Watches stay: `devbox watch cancel` drops those."""
    data = _load()
    mine = data["waits"].get(session, {})
    keys = [k for k, w in mine.items() if _matches(w, ref, pane)]
    dropped = sorted({mine.pop(k)["ref"] for k in keys})
    if dropped:
        _save(data)
    return dropped


def cancel_ids(session, ids=None):
    """Drop SESSION's waits whose id is in IDS (all of them without IDS); returns the waits dropped."""
    data = _load()
    mine = data["waits"].get(session, {})
    keys = [k for k, w in mine.items() if not ids or w["id"] in ids]
    dropped = sorted((mine.pop(k) for k in keys), key=lambda w: w["since"])
    if dropped:
        _save(data)
    return dropped


def listing(session, everything=False):
    """SESSION's pending wait-ci waits, oldest first; with EVERYTHING, its watches too."""
    waits = _load()["waits"].get(session, {}).values()
    return sorted((w for w in waits if everything or until(w) == "ci"), key=lambda w: w["since"])


def pending():
    """True while any session waits on GitHub, so the watcher polls fast."""
    return any(kind(w) in GITHUB_KINDS for _, w in all_waits())


def waiting(session, ref):
    """True while any pane of SESSION waits on REF's CI: the wait's message reports failed checks, not the
    watcher's blocker. A wait for a merge or for green CI reports none, so the blocker still goes out."""
    return any(kind(w) == "pr" and until(w) in CI_REPORTS and _key(w["ref"]) == _key(ref)
               for w in _load()["waits"].get(session, {}).values())


def all_waits():
    """[(session, wait)] for every pending wait."""
    return [(session, wait) for session, waits in _load()["waits"].items() for wait in waits.values()]


def active(wait, now):
    """True while WAIT can still end: one past its deadline is only waiting for the watcher to drop it."""
    return wait.get("deadline", now) > now


def holding(now):
    """The sessions with an active wait or watch: an agent inside one is waiting, not stalled."""
    return {session for session, wait in all_waits() if active(wait, now)}


def _stored(data, session, wait):
    key = _wait_key(wait)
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
