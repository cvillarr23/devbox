"""A sender's pairing with a telemetry collector, and the pusher's own state. Files only: the CLI pairs and
unpairs through here directly, because the gateway refuses those user actions on the control socket.

- <state>/stats/push-token (0600): {token, access_id?, access_secret?}, the push token and the optional
  Cloudflare Access service token. Never in config.toml, session env, logs or `view()`.
- <state>/stats/push.json (0600): the collector URL, when it was paired, the days the collector accepted
  (`sent_days`, which push_body reads, and `sent_to`, the collector they went to) and the pusher's schedule,
  backoff and the collector's controls (`pause_until`, `min_schema`).

Not part of the remote helper bundle: only the gateway's machine has it.
"""
import contextlib
import datetime
import fcntl
import ipaddress
import json
import os
import time
import urllib.parse

from devbox.store import devbox_store as store
from devbox.store import stats, stats_collector, telemetry_catalog

PUSH_FILE = "push.json"
TOKEN_FILE = "push-token"
KEEP_SENT_DAYS = 15  # the collector refuses days older than 14, so older sent days say nothing
DEV_ENV = "DEVBOX_TELEMETRY_DEV"


def dev(env=None):
    """True when DEVBOX_TELEMETRY_DEV=1 allows a loopback http:// collector, for tests."""
    return ((os.environ if env is None else env).get(DEV_ENV) or "").strip() == "1"


def check_url(url, env=None):
    """The collector's origin (scheme://host[:port]) from URL. Raises ValueError unless it is https://, or
    http:// to a loopback address with DEVBOX_TELEMETRY_DEV=1."""
    parts = urllib.parse.urlsplit((url or "").strip())
    if parts.scheme not in ("https", "http") or not parts.hostname:
        raise ValueError("The collector URL must look like https://devbox.example.com")
    if parts.username or parts.password or parts.query or parts.fragment or parts.path not in ("", "/"):
        raise ValueError("The collector URL is the gateway's address only, with no path, query or login")
    if parts.scheme == "http" and not (_loopback(parts.hostname) and dev(env)):
        raise ValueError("The collector URL must be https:// (http:// only to 127.0.0.1 with %s=1)" % DEV_ENV)
    return "%s://%s" % (parts.scheme, parts.netloc.lower())


def _loopback(host):
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def pair(url, token, access_id=None, access_secret=None, env=None):
    """Save the pairing and turn the Send switch on: pairing is the consent. Raises ValueError for a bad URL or
    token, or when DO_NOT_TRACK, DEVBOX_TELEMETRY or a config lock has turned telemetry off."""
    origin = check_url(url, env)
    secret = _checked_token(token, access_id, access_secret)
    decided = stats.telemetry_consent(env)
    if _decided_elsewhere(decided) and not decided["enabled"]:
        raise ValueError("telemetry is turned off by %s; change it where that is set" % decided["source"])
    with _locked():
        _write(_token_path(), json.dumps(secret))
        write_state(_paired_state(read_state(), origin))
    if not _decided_elsewhere(decided):
        stats.set_consent(True, env)
    return view(env)


def _decided_elsewhere(consent):
    return consent["source"] not in ("unpaired", "consent.json", "default")


def _paired_state(state, origin):
    """A fresh push.json for ORIGIN: no backoff, pause or schema from before. The sent days stay only when it
    is the collector they were sent to."""
    days = state.get("sent_days") if state.get("sent_to") == origin else []
    return {"url": origin, "paired_at": int(time.time()), "sent_to": origin, "sent_days": days or []}


def _checked_token(token, access_id, access_secret):
    """{token, access_id?, access_secret?}, or ValueError when the push token or the Access pair is malformed."""
    token = (token or "").strip()
    if not token.startswith(stats_collector.TOKEN_PREFIX) or len(token) > 200 or any(c.isspace() for c in token):
        raise ValueError("The push token starts with %s: copy it from `devbox stats add-install` on the collector"
                         % stats_collector.TOKEN_PREFIX)
    access_id, access_secret = (access_id or "").strip(), (access_secret or "").strip()
    if bool(access_id) != bool(access_secret):
        raise ValueError("The Access service token needs both its client ID and its secret")
    return {"token": token, **({"access_id": access_id, "access_secret": access_secret} if access_id else {})}


def unpair(env=None):
    """Forget the collector and the tokens and stop sending. The sent days stay: they say what that collector
    already has, should the install pair with it again."""
    with _locked():
        try:
            os.unlink(_token_path())
        except FileNotFoundError:
            pass
        state = read_state()
        write_state({"sent_to": state.get("sent_to"), "sent_days": state.get("sent_days") or []})
    stats.drop_buffer()
    return view(env)


def pairing_of(state):
    """What identifies one pairing: a pair, unpair or new pair changes it."""
    return state.get("url"), state.get("paired_at")


def update_state(change, pairing):
    """Apply CHANGE(state) -> dict of keys to push.json, only while it is still paired as PAIRING (pairing_of).
    The pusher's writes go through here, so a push that ends after the user unpaired, or paired again, changes
    nothing and can never bring a pairing back. Returns whether it wrote."""
    with _locked():
        state = read_state()
        if pairing_of(state) != pairing or not paired():
            return False
        write_state({**state, **change(state)})
        return True


def credentials_while_paired(pairing):
    """The tokens, checked under the lock right before a push: None when the pairing is gone or changed."""
    with _locked():
        return credentials() if pairing_of(read_state()) == pairing and paired() else None


def paired():
    """True while a collector URL and a push token are saved and the collector hasn't refused the token."""
    state = read_state()
    return bool(state.get("url")) and not state.get("unpaired_by_collector") and bool(credentials())


def credentials():
    """{token, access_id?, access_secret?} for the pusher, or None. Never show or log what this returns."""
    try:
        with open(_token_path()) as f:
            found = json.load(f)
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) and isinstance(found.get("token"), str) else None


def view(env=None):
    """What the Settings card, `devbox telemetry status` and `devbox doctor` show. Whether a token is set,
    never the token."""
    state, secret = read_state(), credentials() or {}
    url = state.get("url")
    return {"paired": bool(url) and bool(secret) and not state.get("unpaired_by_collector"),
            "url": url, "collector_host": urllib.parse.urlsplit(url).hostname if url else None,
            "token_set": bool(secret), "access_set": bool(secret.get("access_id")),
            "paired_at": state.get("paired_at"), "unpaired_by_collector": bool(state.get("unpaired_by_collector")),
            "last_push": state.get("last_push"), "last_result": state.get("last_result"),
            "next_push": state.get("next_push"), "paused_until": _paused_until(state),
            "retry_at": state.get("retry_at"), "outdated": outdated(state), "dev": dev(env)}


def _paused_until(state):
    until = state.get("pause_until")
    return until if isinstance(until, (int, float)) and until > time.time() else None


def outdated(state):
    """True when the collector's min_schema is above this devbox's catalog schema: update devbox to keep sending."""
    minimum = state.get("min_schema")
    return isinstance(minimum, int) and minimum > telemetry_catalog.SCHEMA


def read_state():
    try:
        with open(_state_path()) as f:
            found = json.load(f)
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def write_state(state):
    """Write push.json, with sent_days sorted and cut to the days the collector would still take."""
    days = sorted({d for d in state.get("sent_days") or [] if isinstance(d, str)})
    _write(_state_path(), json.dumps({**state, "sent_days": [d for d in days if d >= _oldest_kept()]},
                                     sort_keys=True))


def _oldest_kept():
    today = datetime.datetime.now(datetime.timezone.utc).date()
    return (today - datetime.timedelta(days=KEEP_SENT_DAYS)).isoformat()


@contextlib.contextmanager
def _locked():
    """Pairing, unpairing and the pusher's writes take turns on push.json."""
    with open(os.path.join(stats._dir(), PUSH_FILE + ".lock"), "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def _state_path():
    return os.path.join(stats._dir(), PUSH_FILE)


def _token_path():
    return os.path.join(stats._dir(), TOKEN_FILE)


def _write(path, text):
    store._atomic_write(path, text, 0o600)
