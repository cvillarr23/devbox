"""CI waits an agent handed to devbox: `devbox wait-ci` stores one, the PR watcher ends it.

A wait names a session and a PR ("owner/repo#N"). The watcher polls the waited PRs fast while any is
pending (pr_watcher.wait_cycle) and, when the head commit's CI finishes or a check fails, sends the
session one `github` message and drops the wait. The agent ends its turn instead of polling GitHub.
"""
import json
import re
import time
from pathlib import Path

from devbox.store import devbox_store as store

DEFAULT_TIMEOUT = 2 * 3600
MAX_TIMEOUT = 24 * 3600
NO_CHECKS_GRACE = 5 * 60  # a commit with no checks this long after the wait began has no CI to wait for
REF_RE = re.compile(r"^([\w.-]+/[\w.-]+)#(\d+)$")
URL_RE = re.compile(r"^https://github\.com/([\w.-]+/[\w.-]+)/pull/(\d+)(?:[/?#].*)?$")
NUMBER_RE = re.compile(r"^#?(\d+)$")


def _path():
    return Path(store.state_dir()) / "ci-waits.json"


def _load():
    try:
        data = json.loads(_path().read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(data):
    store._atomic_write(str(_path()), json.dumps({s: w for s, w in data.items() if w}, sort_keys=True))


def _key(ref):
    """GitHub owner and repository names are case-insensitive."""
    return ref.lower()


def parse_ref(text, known=None):
    """"owner/repo#N" from TEXT: that form, a PR URL, or a bare number in KNOWN's repository (KNOWN is the
    session's own PR ref). Raises ValueError when TEXT names no PR."""
    text = (text or "").strip()
    for pattern in (REF_RE, URL_RE):
        found = pattern.match(text)
        if found:
            return "%s#%s" % found.groups()
    found = NUMBER_RE.match(text)
    if found and known:
        return "%s#%s" % (known.rsplit("#", 1)[0], found.group(1))
    if found:
        raise ValueError("this session has no known PR to take the repository from; give owner/repo#%s" % found.group(1))
    raise ValueError("give the PR as owner/repo#N, a PR URL or a number")


def add(session, ref, timeout=None, pane=None, now=None):
    """Start (or restart) SESSION's wait on REF; returns the stored wait."""
    now = now or time.time()
    timeout = DEFAULT_TIMEOUT if timeout is None else min(max(int(timeout), 60), MAX_TIMEOUT)
    data = _load()
    wait = {"ref": ref, "pane": pane, "since": now, "deadline": now + timeout, "sha": ""}
    data.setdefault(session, {})[_key(ref)] = wait
    _save(data)
    return wait


def cancel(session, ref=None):
    """Drop SESSION's wait on REF, or all its waits; returns the refs dropped."""
    data = _load()
    mine = data.get(session, {})
    keys = [_key(ref)] if ref else list(mine)
    dropped = [mine.pop(k)["ref"] for k in keys if k in mine]
    if dropped:
        _save(data)
    return dropped


def listing(session):
    """SESSION's pending waits, oldest first."""
    return sorted(_load().get(session, {}).values(), key=lambda w: w["since"])


def pending():
    """True while any session waits on CI, so the watcher polls fast."""
    return any(_load().values())


def waiting(session, ref):
    """True while SESSION waits on REF: the wait's message reports failed checks, not the watcher's blocker."""
    return _key(ref) in _load().get(session, {})


def all_waits():
    """[(session, wait)] for every pending wait."""
    return [(session, wait) for session, waits in _load().items() for wait in waits.values()]


def update(session, wait):
    """Store WAIT again (its head commit moved); a no-op once it was dropped."""
    data = _load()
    if _key(wait["ref"]) in data.get(session, {}):
        data[session][_key(wait["ref"])] = wait
        _save(data)


def drop_sessions(live):
    """Drop the waits of sessions no longer in LIVE."""
    data = _load()
    gone = [s for s in data if s not in live]
    for session in gone:
        del data[session]
    if gone:
        _save(data)
