"""The telemetry push body: what the next push to the collector would send, byte for byte.

The pusher and the viewer (`devbox telemetry show`, the dashboard's "View next push") both build the body here,
so what the user sees is what is sent. Everything here only reads: `<state>/stats/push.json` belongs to the
pusher. Not part of the remote helper bundle: the CLI reaches it over the gateway.
"""
import json
import os
import platform
import sys
import time

from devbox.install import release
from devbox.store import devbox_store as store
from devbox.store import environments, stats, telemetry_catalog, telemetry_scrub

MAX_ROWS = 14
PUSH_FILE = "push.json"


def next_push(now=None, max_rows=MAX_ROWS, meter=None):
    """{schema, install, rows, withheld}: the closed days not yet sent, oldest first, then today's open row, at
    most MAX_ROWS of them (the newest are kept). Days with nothing counted are left out, so a new install doesn't
    send empty days. METER is the gateway's TickMeter, for the status ticks it has not flushed yet, so
    today's row is what a push would carry at this moment. A row the catalog or the scrubber refuses is left
    out and listed under `withheld` as {day, reason}, so one bad day doesn't hold back the others; encode()
    never sends `withheld`. Raises telemetry_catalog.CatalogError if `install` is not allowed in a push."""
    now = time.time() if now is None else now
    rows = stats.report(since=max_rows, now=now, meter=meter)["days"]
    body = _body([])
    for row in _pending(rows, sent_days())[-max_rows:]:
        _sort_row(body, row)
    return body


def export_body(now=None, meter=None):
    """The same shape as next_push, with every row the rollup keeps, sent or not."""
    now = time.time() if now is None else now
    rows = stats.report(since=stats.MAX_SINCE, now=now, meter=meter)["days"]
    return _body([r for r in rows if not r["closed"] or _has_data(r)])


def encode(body):
    """The exact JSON bytes of BODY before the pusher gzips them: everything but `withheld`."""
    sent = {k: v for k, v in body.items() if k != "withheld"}
    return json.dumps(sent, sort_keys=True, separators=(",", ":")).encode()


def pretty(body):
    """BODY as indented JSON for people; json.loads of it equals json.loads(encode(body))."""
    return json.dumps(body, sort_keys=True, indent=2)


def sent_days():
    """The days the pusher recorded as accepted; none when push.json is missing or unreadable."""
    try:
        with open(os.path.join(store.state_dir(), stats.DIR, PUSH_FILE)) as f:
            days = json.load(f).get("sent_days")
    except (OSError, ValueError, AttributeError):
        return set()
    return {d for d in days if isinstance(d, str)} if isinstance(days, list) else set()


def _pending(rows, sent):
    return [r for r in rows if not r["closed"] or (r["day"] not in sent and _has_data(r))]


def _has_data(row):
    return bool(row["counters"] or row["histograms"])


def _body(rows):
    return {"schema": telemetry_catalog.SCHEMA, "install": _install(),
            "rows": [_wire_row(r) for r in rows]}


def _wire_row(row):
    """ROW with private skills named `other`, checked against the catalog."""
    return telemetry_catalog.validate_row(telemetry_scrub.public_row(row))


def _sort_row(body, row):
    """Add ROW to BODY's rows, or to `withheld` with the reason the catalog or the scrubber refuses it."""
    try:
        checked = _wire_row(row)
    except telemetry_catalog.CatalogError:  # its message may quote the refused value: never shown
        body.setdefault("withheld", []).append({"day": row.get("day"), "reason": "catalog"})
        return
    found = telemetry_scrub.scan(checked)
    if found:
        body.setdefault("withheld", []).append({"day": row.get("day"), "reason": found})
    else:
        body["rows"].append(checked)


def _install():
    return telemetry_catalog.validate_install({
        "devbox_version": release.version(), "deploy": _deploy(), "platform": _platform(), "arch": _arch(),
        "env_types": _env_types()})


def _deploy():
    if os.environ.get("DEVBOX_NATIVE") == "1":
        return "native"
    return "kubernetes" if os.environ.get("KUBERNETES_SERVICE_HOST") else "docker"


def _platform():
    return "darwin" if sys.platform == "darwin" else "linux"


def _arch():
    return "arm64" if platform.machine() in ("arm64", "aarch64") else "x86_64"


def _env_types():
    return sorted({c["type"] for c in environments.load().values()})
