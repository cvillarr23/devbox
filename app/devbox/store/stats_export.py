"""The read-only stats export: its token, and the collector's rows as flat records for Grafana (Infinity).

`<state>/stats/export-token.json` (0600) holds `{token_sha256, scope, created}` for the one export token, or
nothing. It is kept apart from installs.json, so it is never an install: it can't push, and it shows in no
install list. The token is returned once, when it is created. Gateway only, like the collector.
"""
import json
import os
import secrets
import time

from devbox.store import devbox_store as store
from devbox.store import settings_registry, stats, telemetry_scrub
from devbox.store import stats_collector as collector

SCOPE = "stats.read"
TOKEN_PREFIX = "dbxe_"
DEFAULT_SINCE = 30
MAX_RECORDS = 50_000


class NoToken(LookupError):
    """There is no export token to revoke: 404."""


class TooMany(ValueError):
    """The export is over MAX_RECORDS: 413."""


def create():
    """A new export token, returned once; only its SHA-256 is kept. Refused while one exists, so a second
    create can't silently cut off the reader that holds the first."""
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    with collector._locked(_path() + ".lock"):
        if _entry():
            raise ValueError("an export token already exists: revoke it first")
        entry = {"token_sha256": collector._sha256(token), "scope": SCOPE, "created": int(time.time())}
        store._atomic_write(_path(), json.dumps(entry, sort_keys=True) + "\n", 0o600)
    return token


def revoke():
    with collector._locked(_path() + ".lock"):
        if not _entry():
            raise NoToken("there is no export token")
        os.unlink(_path())


def view():
    """{created} of the export token, or None: never its hash."""
    entry = _entry()
    return {"created": entry.get("created")} if entry else None


def token_ok(token):
    """Whether TOKEN is the live export token."""
    if not isinstance(token, str) or not token.startswith(TOKEN_PREFIX):
        return False
    entry = _entry()
    matches = secrets.compare_digest(entry.get("token_sha256", ""), collector._sha256(token))
    return matches and entry.get("scope") == SCOPE


def records(install=collector.ALL, since=DEFAULT_SINCE, now=None, meter=None):
    """The last SINCE days of INSTALL (a name, `this` or `all`) as flat records, one per value:
    {day, install, devbox_version, name, <the event's fields>, value}. `all` tags each install's records and
    sums nothing. Raises UnknownInstall, TooMany, or ValueError for a bad SINCE."""
    found = []
    for name, version, rows in collector.install_rows(install, since, now, meter):
        for row in _exported_rows(name, rows):
            found.extend(_row_records(name, version, row))
            if len(found) > MAX_RECORDS:
                raise TooMany("over %d records: use a smaller since or one install" % MAX_RECORDS)
    return found


def _exported_rows(install, rows):
    """ROWS as the export token's reader may see them. This install's own rows never name a model, and name
    private skills only when the user allowed it; the rows another install pushed never held either."""
    if install != collector.THIS:
        return rows
    public = (telemetry_scrub.without_models if settings_registry.get("telemetry.export_skill_names")
              else telemetry_scrub.public_row)
    return [public(row) for row in rows]


def _row_records(install, version, row):
    """One rollup ROW's records. VERSION is None for a stored row, which carries the one it was pushed with."""
    version = version or (row.get("install") or {}).get("devbox_version") or "unknown"
    common = {"day": row["day"], "install": install, "devbox_version": version}
    found = [_record(common, counter, counter["value"]) for counter in row["counters"]]
    for histogram in row["histograms"]:
        found.extend(_bucket_records(common, histogram))
    return found


def _bucket_records(common, histogram):
    """One record per non-empty bucket: `le` is its upper edge, null for the overflow bucket."""
    edges = [*histogram["edges"], None]
    return [{**_record(common, histogram, count), "le": le} for le, count in zip(edges, histogram["counts"]) if count]


def _record(common, item, value):
    """The fields go first, so one can never overwrite the record's own keys."""
    return {**item["fields"], **common, "name": item["name"], "value": value}


def _entry():
    return collector._read_json(_path())


def _path():
    return os.path.join(collector._dir(), "export-token.json")
