"""Whether the gateway can read GitHub right now, as its own gh calls found it.

One entry per channel, a way the gateway learns about GitHub: `api` is the PR watcher's `gh api` reads, `push` the
`gh event listen` streams of pr_events (a push failure only means CI waits poll). Each call
notes its outcome; a channel's entry is {ok, kind, reason, since, at}, where KIND is `auth` (gh is logged out or
its token was refused), `missing` (no gh on the gateway) or `error` (anything that may pass: a timeout, a 5xx, a
rate limit). `auth` and `missing` do not pass by themselves, so `devbox wait-ci` refuses a wait while the `api`
channel is in one of them and a pending wait ends at once.

Kept in memory: the watcher's pass reads GitHub once a minute whatever else happens, so the state is never older
than that, and a restart starts unknown, which counts as readable.
"""
import sys
import time

from devbox.secrets.gh_token import trim

FATAL = ("auth", "missing")
LOGGED_OUT = ("gh auth login", "GH_TOKEN")
REFUSED = ("HTTP 401", "Bad credentials")
ANSWERED = ("Could not resolve to a",)  # GitHub read the request and says there is no such thing: gh works

_channels = {}


def classify(exc):
    """{kind, reason} for a failed gh call, or None when the failure is GitHub's own answer."""
    text = str(exc)
    if any(mark in text for mark in ANSWERED):
        return None
    if isinstance(exc, FileNotFoundError):
        return {"kind": "missing", "reason": "gh is not installed on the gateway"}
    if any(mark in text for mark in LOGGED_OUT):
        return {"kind": "auth", "reason": "not logged in"}
    if any(mark in text for mark in REFUSED):
        return {"kind": "auth", "reason": "token refused: " + trim(text)}
    return {"kind": "error", "reason": trim(text) if text else type(exc).__name__}  # a timeout has no message


def note(channel, exc=None, now=None):
    """Record CHANNEL's latest gh call: EXC is how it failed, None when it worked. Logs a line when the channel
    starts failing, changes how it fails, or works again."""
    now = now or time.time()
    failure = classify(exc) if exc is not None else None
    old = _channels.get(channel)
    entry = _entry(failure, old, now)
    _channels[channel] = entry
    if _flipped(old, entry):
        print(_log_line(channel, entry), file=sys.stderr, flush=True)
    return entry


def _entry(failure, old, now):
    """The channel's new entry; SINCE stays while the state is the same."""
    ok = failure is None
    kind, reason = (None, "") if ok else (failure["kind"], failure["reason"])
    same = old is not None and old["ok"] == ok and old["kind"] == kind
    return {"ok": ok, "kind": kind, "reason": reason, "since": old["since"] if same else now, "at": now}


def _flipped(old, entry):
    """True when a line is worth logging: a first failure, a new kind of failure, or a recovery."""
    if old is None:
        return not entry["ok"]
    return old["ok"] != entry["ok"] or old["kind"] != entry["kind"]


def _log_line(channel, entry):
    if entry["ok"]:
        return "github: %s reads work again" % channel
    return "github: %s reads failing (%s): %s" % (channel, entry["kind"], entry["reason"])


def fatal(failure):
    """True for a FAILURE that does not pass by itself."""
    return bool(failure) and failure["kind"] in FATAL


def blocked(channel="api"):
    """CHANNEL's failure entry while it cannot pass by itself (logged out, token refused, no gh), else None."""
    entry = _channels.get(channel)
    return entry if fatal(entry) else None


def advice(failure):
    """What to tell an agent or the user about a FAILURE that blocked() returned, as a clause."""
    if failure["kind"] == "missing":
        return "gh is not installed on the gateway"
    if failure["reason"] == "not logged in":
        return "the gateway's gh is not logged in (Settings → Integrations → GitHub, gh auth login or GH_TOKEN)"
    return "GitHub refused the gateway's gh token (%s); log in again under Settings → Integrations → GitHub or replace GH_TOKEN" % (
        failure["reason"].removeprefix("token refused: "))


def summary():
    """{channel: entry} for doctor and the GitHub settings."""
    return {channel: dict(entry) for channel, entry in _channels.items()}


def forget(channel):
    """Drop what CHANNEL last found, after a login made it moot."""
    _channels.pop(channel, None)


def reset():
    _channels.clear()
