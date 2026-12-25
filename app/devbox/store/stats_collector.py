"""The telemetry collector: the installs that may push their daily rollup rows to this gateway, and the rows they pushed.

`<state>/stats/installs.json` (0600) holds one entry per install, `{name, token_sha256, scope, created,
last_push, last_install}`. The push token itself is shown once, when the install is added, and never stored.
`<state>/stats/installs/<name>/daily.jsonl` (0600) holds that install's rows, one per day, each with the
`install` envelope it came with. `<state>/stats/collector.json` holds the user's collector controls.

The install name always comes from the token, never from a push body. A push replaces the rows for its days
under that install's file lock and writes the file atomically, so two pushes from one install can't interleave.
Rows older than RETENTION_DAYS are pruned on every write and once a day. Not part of the remote helper bundle:
only the gateway collects.
"""
import collections
import contextlib
import datetime
import fcntl
import hashlib
import json
import os
import re
import secrets
import shutil
import threading
import time

from devbox.store import devbox_store as store
from devbox.store import stats
from devbox.store import telemetry_catalog as catalog

NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
THIS = "this"          # the collector's own rollup, read in place
ALL = "all"            # every install's rows summed
RESERVED = (THIS, ALL)
SCOPE = "stats.push"
TOKEN_PREFIX = "dbxp_"
RETENTION_DAYS = 730
MAX_AGE_DAYS = 14      # a pushed row's day may be at most this many days before today
MAX_ROWS = 14
MAX_ITEMS = 2000       # counters and histograms in one push, all rows together
RATE_PUSHES, RATE_WINDOW = 12, 3600
MIN_SCHEMAS = tuple(s for s in (catalog.SCHEMA - 1, catalog.SCHEMA) if s >= 1)

_registry_lock = threading.Lock()   # installs.json, within this process; the file lock covers the CLI
_rate_lock = threading.Lock()
_pushes = collections.defaultdict(collections.deque)


class BadEnvelope(ValueError):
    """The push body is not a push envelope: 400."""


class TooLarge(ValueError):
    """The push is over a cap: 413."""


class UnknownToken(LookupError):
    """The push token is unknown or was revoked: 401."""


class UnknownInstall(LookupError):
    """No install by that name: 404."""


# Installs.

def add(name):
    """A new install NAME and its push token. The token is returned once; only its SHA-256 is kept."""
    _check_name(name)
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    with _registry() as entries:
        if any(e["name"] == name for e in entries):
            raise ValueError("an install named %s already exists" % name)
        entries.append({"name": name, "token_sha256": _sha256(token), "scope": SCOPE, "created": int(time.time()),
                        "last_push": None, "last_install": None})
    return token


def revoke(name):
    """Delete NAME's token, so its next push gets 401. Its rows stay until forget."""
    with _registry() as entries:
        if not any(e["name"] == name for e in entries):
            raise UnknownInstall("no install named %s has a token" % name)
        entries[:] = [e for e in entries if e["name"] != name]


def forget(name, keep_token=False):
    """Delete NAME's rows and, unless KEEP_TOKEN, its token."""
    if name in RESERVED or not NAME.fullmatch(name or ""):
        raise ValueError("%r is not an install that can be forgotten" % (name,))
    with _registry() as entries:
        folder = _install_dir(name)
        if not os.path.isdir(folder) and not any(e["name"] == name for e in entries):
            raise UnknownInstall("no install named %s" % name)
        if not keep_token:
            entries[:] = [e for e in entries if e["name"] != name]
        with _install_locked(name):
            shutil.rmtree(folder, ignore_errors=True)


def installs():
    """Every install with a token or rows, by name: no token hashes."""
    entries = {e["name"]: e for e in _read_registry()}
    names = sorted(set(entries) | set(_names_with_rows()))
    return [_install_view(n, entries.get(n)) for n in names]


def _install_view(name, entry):
    entry = entry or {}
    return {"name": name, "token": bool(entry), "created": entry.get("created"), "last_push": entry.get("last_push"),
            "last_install": entry.get("last_install")}


def install_for(token):
    """The install NAME a push TOKEN belongs to, or None for an unknown, revoked or other-scope token."""
    if not isinstance(token, str) or not token.startswith(TOKEN_PREFIX):
        return None
    return _match(_read_registry(), token)


def _match(entries, token):
    digest = _sha256(token)
    found = None
    for entry in entries:  # every entry is compared, so the time doesn't depend on which one matches
        if secrets.compare_digest(entry.get("token_sha256", ""), digest) and entry.get("scope") == SCOPE:
            found = entry["name"]
    return found


def _check_name(name):
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise ValueError("an install name is 1-32 lowercase letters, digits and dashes, starting with a letter or digit")
    if name in RESERVED:
        raise ValueError("%s is reserved" % name)


def _sha256(token):
    return hashlib.sha256(token.encode()).hexdigest()


# The collector's controls.

def config():
    """{collect, pause_until, min_schema}: whether this gateway accepts pushes, when senders may resume, and the
    lowest schema they may send. A pause that has passed reads as None."""
    found = _read_json(_config_path())
    pause = found.get("pause_until")
    return {"collect": found.get("collect") is True,
            "pause_until": pause if isinstance(pause, str) and _future(pause) else None,
            "min_schema": found.get("min_schema") if found.get("min_schema") in MIN_SCHEMAS else MIN_SCHEMAS[0]}


def set_config(changes):
    """Apply CHANGES, a dict of some of collect, pause_until and min_schema; the new config."""
    if not isinstance(changes, dict) or not changes or set(changes) - {"collect", "pause_until", "min_schema"}:
        raise ValueError("Body must be an object of collect, pause_until and min_schema")
    _check_config(changes)
    with _locked(_config_path() + ".lock"):
        stored = {**config(), **changes}
        store._atomic_write(_config_path(), json.dumps(stored, sort_keys=True) + "\n", 0o600)
    return config()


def _check_config(changes):
    if "collect" in changes and not isinstance(changes["collect"], bool):
        raise ValueError("collect must be true or false")
    if "min_schema" in changes and (isinstance(changes["min_schema"], bool) or changes["min_schema"] not in MIN_SCHEMAS):
        raise ValueError("min_schema must be one of %s" % ", ".join(map(str, MIN_SCHEMAS)))
    pause = changes.get("pause_until")
    if pause is not None and not (isinstance(pause, str) and _parse_time(pause) and _future(pause)):
        raise ValueError("pause_until must be a future time like 2026-12-25T12:00:00Z, or null")


def _parse_time(value):
    try:
        found = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return found if found.tzinfo else None


def _future(value, now=None):
    found = _parse_time(value)
    return bool(found) and found.timestamp() > (time.time() if now is None else now)


# Pushes.

def allow_push(name, now=None):
    """None if install NAME may push now, else the seconds until it may. Every authenticated push counts."""
    now = time.time() if now is None else now
    with _rate_lock:
        seen = _pushes[name]
        while seen and seen[0] <= now - RATE_WINDOW:
            seen.popleft()
        if len(seen) >= RATE_PUSHES:
            return max(1, int(seen[0] + RATE_WINDOW - now) + 1)
        seen.append(now)
    return None


def accept_push(token, envelope, now=None):
    """Store the rows of push ENVELOPE for the install TOKEN belongs to: {accepted, rejected, min_schema,
    pause_until?}. A row is rejected on its own, with a reason; no file changes unless some row is accepted.
    Raises BadEnvelope, TooLarge or UnknownToken."""
    now = time.time() if now is None else now
    install = _checked_envelope(envelope)
    controls = config()
    rejected, accepted = [], {}
    if envelope["schema"] < controls["min_schema"] or not catalog.accepts(envelope["schema"]):
        rejected = [{"day": _day_of(r), "reason": "schema %r is not accepted" % (envelope["schema"],)} for r in envelope["rows"]]
    else:
        accepted, rejected = _checked_rows(envelope["rows"], now)
    with _registry() as entries:  # under the lock, so a token revoked since the route checked it can't write
        name = _match(entries, token)
        if name is None:
            raise UnknownToken("unknown or revoked push token")
        if accepted:
            _store_rows(name, {d: {**row, "install": install} for d, row in accepted.items()}, now)
        for entry in entries:
            if entry["name"] == name:
                entry.update(last_push=int(now), last_install=install)
    return _push_reply(sorted(accepted), rejected, controls)


def _push_reply(accepted, rejected, controls):
    reply = {"accepted": accepted, "rejected": rejected, "min_schema": controls["min_schema"]}
    if controls["pause_until"]:
        reply["pause_until"] = controls["pause_until"]
    return reply


def _checked_envelope(envelope):
    """ENVELOPE's install, cleaned, after checking its shape and caps."""
    if not isinstance(envelope, dict) or set(envelope) != {"schema", "install", "rows"}:
        raise BadEnvelope("a push has exactly schema, install and rows")
    if isinstance(envelope["schema"], bool) or not isinstance(envelope["schema"], int):
        raise BadEnvelope("schema must be an integer")
    if not isinstance(envelope["rows"], list):
        raise BadEnvelope("rows must be a list")
    if len(envelope["rows"]) > MAX_ROWS:
        raise TooLarge("at most %d rows in a push" % MAX_ROWS)
    if sum(_items(r) for r in envelope["rows"]) > MAX_ITEMS:
        raise TooLarge("at most %d counters and histograms in a push" % MAX_ITEMS)
    try:
        return catalog.validate_install(envelope["install"])
    except catalog.CatalogError as e:
        raise BadEnvelope(str(e)) from None


def _items(row):
    if not isinstance(row, dict):
        return 0
    return sum(len(row[k]) for k in ("counters", "histograms") if isinstance(row.get(k), list))


def _checked_rows(rows, now):
    """({day: cleaned row}, [{day, reason}]) for pushed ROWS."""
    today, oldest = stats._day(now), stats._day(now - MAX_AGE_DAYS * 86400)
    accepted, rejected = {}, []
    for row in rows:
        try:
            clean = catalog.validate_row(row)
        except catalog.CatalogError as e:
            rejected.append({"day": _day_of(row), "reason": str(e)})
            continue
        reason = _day_problem(clean["day"], today, oldest, accepted)
        if reason:
            rejected.append({"day": clean["day"], "reason": reason})
        else:
            accepted[clean["day"]] = clean
    return accepted, rejected


def _day_problem(day, today, oldest, accepted):
    """Why a row for DAY can't be stored, or None."""
    try:
        datetime.date.fromisoformat(day)
    except ValueError:
        return "day is not a date"
    if day > today:
        return "day is in the future"
    if day < oldest:
        return "day is more than %d days ago" % MAX_AGE_DAYS
    if day in accepted:
        return "day appears twice in this push"
    return None


def _day_of(row):
    day = row.get("day") if isinstance(row, dict) else None
    return day if isinstance(day, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) else None


def _store_rows(name, rows, now):
    """Replace NAME's rows for the days in ROWS and prune old ones, under its lock, atomically."""
    with _install_locked(name):
        kept = {r["day"]: r for r in _read_rows(name)}
        kept.update(rows)
        _write_rows(name, kept, now)


def _write_rows(name, kept, now):
    cutoff = stats._day(now - RETENTION_DAYS * 86400)
    text = "".join(stats._line(kept[d]) for d in sorted(kept) if d >= cutoff)
    store._atomic_write(_rows_path(name), text, 0o600)


# Retention.

def prune_all(now=None):
    """Drop every install's rows older than RETENTION_DAYS. The names it pruned."""
    now = time.time() if now is None else now
    cutoff = stats._day(now - RETENTION_DAYS * 86400)
    pruned = []
    for name in _names_with_rows():
        with _install_locked(name):
            kept = {r["day"]: r for r in _read_rows(name)}
            if any(d < cutoff for d in kept):
                _write_rows(name, kept, now)
                pruned.append(name)
    return pruned


# Reading.

def report(install=THIS, since=7, now=None, meter=None):
    """{install, since, days, summary} like stats.report, for INSTALL: this gateway's own rollup, a stored
    install's rows, or all of them summed per day. Raises UnknownInstall."""
    since = stats._since(since)
    now = time.time() if now is None else now
    days = [stats._day(now - i * 86400) for i in reversed(range(since))]
    sources = _sources(install, days, now, meter)
    rows = sources[0][1] if len(sources) == 1 else [_merged(day_rows) for day_rows in zip(*[r for _, r in sources])]
    summary = stats.summarize(rows)
    summary["reliability"]["by_version"] = stats.reliability_by_version(_by_version(sources))
    return {"install": install, "since": since, "days": rows, "summary": summary}


def install_rows(install=ALL, since=7, now=None, meter=None):
    """[(name, version, rows)] for the last SINCE days of each install that INSTALL names, not summed: `all`
    is `this` and every install with rows. Raises UnknownInstall."""
    since = stats._since(since)
    now = time.time() if now is None else now
    days = [stats._day(now - i * 86400) for i in reversed(range(since))]
    names = [THIS, *_names_with_rows()] if install == ALL else [install]
    return [(name, *_sources(name, days, now, meter)[0]) for name in names]


def _sources(install, days, now, meter):
    """[(version, rows)], one per source of INSTALL's rows: this gateway's own rollup, under its own version,
    and/or each stored install's rows, with no version (each stored row carries the one it was pushed with)."""
    if install == THIS:
        return [(_own_version(), stats.report(len(days), now, meter)["days"])]
    if install == ALL:
        own = [(_own_version(), stats.report(len(days), now, meter)["days"])]
        return own + [(None, _stored_rows(n, days)) for n in _names_with_rows()]
    if not isinstance(install, str) or install not in {i["name"] for i in installs()}:
        raise UnknownInstall("no install named %r" % (install,))
    return [(None, _stored_rows(install, days))]


def _by_version(sources):
    """{version: rows}, without empty days: a stored row counts under the version it carries, as an install may update mid-range."""
    found = {}
    for version, rows in sources:
        for row in rows:
            if not (row["counters"] or row["histograms"]):
                continue
            key = version or (row.get("install") or {}).get("devbox_version") or "unknown"
            found.setdefault(key, []).append(row)
    return found


def _own_version():
    from devbox.install import release
    return release.version() or "unknown"


def _stored_rows(name, days):
    kept = {r["day"]: r for r in _read_rows(name)}
    return [kept.get(d) or _empty_row(d) for d in days]


def _empty_row(day):
    return {"day": day, "v": stats.V, "closed": True, "counters": [], "histograms": []}


def _merged(rows):
    """One day's rows from several installs as one row; the summary sums repeated counters."""
    return {"day": rows[0]["day"], "v": stats.V, "closed": all(r.get("closed") for r in rows),
            "counters": [c for r in rows for c in r["counters"]],
            "histograms": [h for r in rows for h in r["histograms"]]}


# Files.

def _dir():
    return stats._dir()


def _installs_root():
    path = os.path.join(_dir(), "installs")
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def _install_dir(name):
    return os.path.join(_installs_root(), name)


def _rows_path(name):
    return os.path.join(_install_dir(name), "daily.jsonl")


def _registry_path():
    return os.path.join(_dir(), "installs.json")


def _config_path():
    return os.path.join(_dir(), "collector.json")


def _names_with_rows():
    root = _installs_root()
    return sorted(n for n in os.listdir(root) if NAME.fullmatch(n) and os.path.isfile(os.path.join(root, n, "daily.jsonl")))


def _read_rows(name):
    try:
        with open(_rows_path(name)) as f:
            lines = f.readlines()
    except OSError:
        return []
    rows = []
    for line in lines:
        with contextlib.suppress(ValueError):
            row = json.loads(line)
            if isinstance(row, dict) and isinstance(row.get("day"), str):
                rows.append(row)
    return rows


def _read_registry():
    found = _read_json(_registry_path()).get("installs")
    return [e for e in found if isinstance(e, dict) and isinstance(e.get("name"), str)] if isinstance(found, list) else []


def _read_json(path):
    try:
        with open(path) as f:
            found = json.load(f)
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


@contextlib.contextmanager
def _registry():
    """installs.json's entries, to change in place; written back atomically when the block ends without error."""
    with _registry_lock, _locked(_registry_path() + ".lock"):
        entries = _read_registry()
        yield entries
        store._atomic_write(_registry_path(), json.dumps({"installs": entries}, indent=1, sort_keys=True) + "\n", 0o600)


@contextlib.contextmanager
def _install_locked(name):
    folder = _install_dir(name)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    with _locked(os.path.join(folder, ".lock")):
        yield


@contextlib.contextmanager
def _locked(path):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT, 0o600)
    with os.fdopen(fd, "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)
