"""The telemetry pusher: a gateway task that sends this install's daily rollup rows to the paired collector.

It runs every `telemetry.push_every` (1h or 24h) at a random minute, and only while consent is on, the install
is paired and the collector hasn't paused it. The body is push_body.next_push, the one `devbox telemetry show`
prints, checked by the catalog and the scrubber before it goes. It goes over HTTPS to the paired host only,
through the proxy in the environment and the CA bundle bin/devbox-net-env builds, and follows no redirect.
What each answer does is the table in docs/design/telemetry.md, "Responses".

Not part of the remote helper bundle: only the gateway runs it.
"""
import asyncio
import datetime
import email.utils
import gzip
import hashlib
import os
import random
import ssl
import time

import aiohttp

from devbox.store import push_body, settings_registry, stats, stats_pairing, telemetry_catalog

PUSH_PATH = "/api/stats/push"
TIMEOUT = 10
PERIODS = {"1h": 3600, "24h": 86400}
BACKOFF_FIRST = 3600
BACKOFF_MAX = 86400
JITTER = 0.1  # each backoff is up to 10% shorter or longer, so senders back from an outage don't line up
STALE_DAYS = 14  # the collector refuses closed days older than this
DAY = 86400


class Pusher:
    """The task started in `lifecycle`. METER is the status hub's TickMeter, so today's row carries the
    ticks it hasn't flushed yet, as `devbox telemetry show` does."""

    def __init__(self, meter=None):
        self.meter = meter
        self.offset = random.random()  # where in each period this install pushes
        self._woken = asyncio.Event()

    def wake(self):
        """Push now instead of at the next slot: the user just paired."""
        self._woken.set()

    async def run(self):
        while True:
            await self._sleep_until(await asyncio.to_thread(self._schedule, time.time()))
            try:
                await self.run_once()
            except Exception as exc:  # the task must outlive any one push
                print("Telemetry push failed: %s" % type(exc).__name__, flush=True)
                stats.count_exception("gateway", exc)

    async def _sleep_until(self, when):
        self._woken.clear()
        try:
            await asyncio.wait_for(self._woken.wait(), max(0.0, when - time.time()))
        except asyncio.TimeoutError:
            pass

    def _schedule(self, now):
        """When the next push should run: the next slot of push_every, or later when backing off or paused.
        It is stored as `next_push`, for `devbox telemetry status` and the Settings card."""
        state = stats_pairing.read_state()
        when = max(next_slot(now, _period(), self.offset), *_holds(state))
        stats_pairing.update_state(lambda _: {"next_push": int(when)}, stats_pairing.pairing_of(state))
        return min(when, now + DAY)  # look again at least daily: pairing from the CLI doesn't wake the task

    async def run_once(self, now=None):
        """One push, or none. Returns what happened, as stored in push.json's `last_result`."""
        now = time.time() if now is None else now
        state = await asyncio.to_thread(stats_pairing.read_state)
        blocked = await asyncio.to_thread(_blocked, state, now)
        if blocked:
            return blocked
        built = await asyncio.to_thread(self._build, state, now)
        if isinstance(built, str):
            return await asyncio.to_thread(_settled, state, {"last_result": built})
        secret = await asyncio.to_thread(stats_pairing.credentials_while_paired, stats_pairing.pairing_of(state))
        if secret is None:
            return "unpaired"  # unpaired while the body was built
        status, retry_after, reply = await send(state["url"], built, secret)
        change = _answered(state, now, status, retry_after, reply, built)
        return await asyncio.to_thread(_settled, state, change)

    def _build(self, state, now):
        """The gzipped body to send, or the reason nothing can be: an install the catalog refuses, or the exact
        bytes the collector already called invalid. Rows push_body withholds are counted once each."""
        _count_aged_out(state, now)
        try:
            body = push_body.next_push(now=now, max_rows=_max_rows(state), meter=self.meter)
        except telemetry_catalog.CatalogError:
            stats.count("telemetry.dropped", reason="bad_field")
            return "invalid_locally"
        _count_withheld(state, body.get("withheld") or [])
        raw = push_body.encode(body)
        if hashlib.sha256(raw).hexdigest() == state.get("bad_body_sha"):
            return "same_as_invalid"
        return gzip.compress(raw)


def next_slot(now, period, offset):
    """The first time after NOW that is OFFSET (0..1) of the way into a PERIOD."""
    start = (now // period) * period + offset * period
    return start if start > now else start + period


def _period():
    return PERIODS.get(settings_registry.get("telemetry.push_every"), PERIODS["1h"])


def _holds(state):
    """The times before which nothing may be sent: the backoff and the collector's pause."""
    return [t for t in (state.get("retry_at"), state.get("pause_until")) if isinstance(t, (int, float))] or [0]


def _max_rows(state):
    rows = state.get("max_rows")
    return rows if isinstance(rows, int) and 1 <= rows <= push_body.MAX_ROWS else push_body.MAX_ROWS


def _blocked(state, now):
    """Why no push may be made now, or None. Telemetry turned off, whoever turned it off, also drops the buffer."""
    if not stats.telemetry_consent()["enabled"]:
        stats.drop_buffer()
        return "off"
    if not stats_pairing.paired():
        return "unpaired"
    if stats_pairing.outdated(state):
        return "outdated"
    if any(t > now for t in _holds(state)):
        return "paused" if (state.get("pause_until") or 0) > now else "backing_off"
    try:
        stats_pairing.check_url(state["url"])  # again: DEVBOX_TELEMETRY_DEV may be gone since pairing
    except ValueError:
        return "bad_url"
    return None


def _count_withheld(state, withheld):
    """Count each withheld day once as telemetry.dropped{push_invalid}; push.json remembers which were counted."""
    counted = set(state.get("withheld_days") or [])
    new = sorted({w["day"] for w in withheld if isinstance(w.get("day"), str)} - counted)
    if new:
        stats.count("telemetry.dropped", len(new), reason="push_invalid")
        keep = sorted(counted | set(new))[-2 * push_body.MAX_ROWS:]
        stats_pairing.update_state(lambda _: {"withheld_days": keep}, stats_pairing.pairing_of(state))


def _count_aged_out(state, now):
    """Count, once, each closed day with data that left the collector's 14-day window unsent."""
    today = stats._day(now)
    oldest = stats._day(now - STALE_DAYS * DAY)
    since = state.get("counted_through") or stats._day((state.get("paired_at") or now) - DAY)
    if since >= oldest:
        return
    span = min(stats.MAX_SINCE, int((stats._day_start(today) - stats._day_start(since)) // DAY) + 1)
    sent = set(state.get("sent_days") or [])
    aged = [r for r in stats.report(since=span, now=now)["days"]
            if since < r["day"] < oldest and r["day"] not in sent and (r["counters"] or r["histograms"])]
    if aged:
        stats.count("telemetry.dropped", len(aged), reason="too_old")
    stats_pairing.update_state(lambda _: {"counted_through": stats._day(now - (STALE_DAYS + 1) * DAY)},
                               stats_pairing.pairing_of(state))


async def send(origin, data, secret):
    """(status, Retry-After, JSON reply) of one push to ORIGIN, or (None, None, None) when it didn't arrive.
    Its own client: trust_env=True, so HTTPS_PROXY applies and a proxy is never bypassed."""
    headers = {"Authorization": "Bearer " + secret.get("token", ""), "Content-Type": "application/json",
               "Content-Encoding": "gzip"}
    if secret.get("access_id"):
        headers.update({"CF-Access-Client-Id": secret["access_id"], "CF-Access-Client-Secret": secret["access_secret"]})
    connector = aiohttp.TCPConnector(ssl=ssl_context())
    try:
        async with aiohttp.ClientSession(connector=connector, timeout=aiohttp.ClientTimeout(total=TIMEOUT),
                                         trust_env=True) as session:
            async with session.post(origin + PUSH_PATH, data=data, headers=headers, allow_redirects=False) as r:
                return r.status, r.headers.get("Retry-After"), await _reply(r)
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
        print("Telemetry push to %s did not arrive: %s" % (origin, type(exc).__name__), flush=True)
        return None, None, None


def ssl_context():
    """Verify the collector against SSL_CERT_FILE, the bundle bin/devbox-net-env builds (the system CAs plus
    DEVBOX_CA_CERTS), loaded explicitly rather than trusting aiohttp's context built at import; else the
    system CAs."""
    return ssl.create_default_context(cafile=os.environ.get("SSL_CERT_FILE") or None)


async def _reply(response):
    try:
        found = await response.json(content_type=None)
    except (ValueError, aiohttp.ClientError):
        return None
    return found if isinstance(found, dict) else None


def _answered(state, now, status, retry_after, reply, data):
    """The push.json keys that STATUS from the collector changes."""
    if status == 200 and reply is not None:
        return _accepted(state, now, reply)
    if status == 400:
        stats.count("telemetry.dropped", reason="push_invalid")
        return {"last_result": "invalid", "bad_body_sha": hashlib.sha256(gzip.decompress(data)).hexdigest()}
    if status == 401:
        print("Telemetry: the collector refused the push token; pair again to keep sending", flush=True)
        return {"last_result": "unpaired_by_collector", "unpaired_by_collector": True}
    if status == 413:
        return {"last_result": "too_large", "max_rows": max(1, _max_rows(state) // 2)}
    return _backed_off(state, now, status, retry_after)


def _accepted(state, now, reply):
    """A 200: the accepted days are sent, the rejected ones counted, and the collector's controls kept."""
    accepted = [d for d in reply.get("accepted") or [] if isinstance(d, str)]
    rejected = reply.get("rejected") if isinstance(reply.get("rejected"), list) else []
    if rejected:
        stats.count("telemetry.dropped", len(rejected), reason="push_rejected")
    minimum = reply.get("min_schema")
    return {"last_result": "ok", "last_push": int(now), "sent_days": (state.get("sent_days") or []) + accepted,
            "min_schema": minimum if isinstance(minimum, int) else None, "pause_until": _instant(reply.get("pause_until")),
            "failures": 0, "retry_at": None, "max_rows": None, "bad_body_sha": None}


def _backed_off(state, now, status, retry_after):
    """Busy, unreachable, redirected or refused: wait 1 h, 2 h, 4 h … up to 24 h, with jitter, or as long as
    Retry-After says, if that is longer. There is no direct-connection fallback."""
    failures = (state.get("failures") or 0) + 1
    wait = min(BACKOFF_MAX, BACKOFF_FIRST * 2 ** min(failures - 1, 16) * random.uniform(1 - JITTER, 1 + JITTER))
    wait = max(wait, min(BACKOFF_MAX, _seconds(retry_after, now)))
    return {"last_result": "network" if status is None else "http_%d" % status, "failures": failures,
            "retry_at": int(now + wait)}


def _seconds(retry_after, now):
    """Retry-After in seconds, as a number or an HTTP date; 0 when missing or unreadable."""
    if not retry_after:
        return 0
    if retry_after.strip().isdigit():
        return int(retry_after)
    try:
        return max(0, email.utils.parsedate_to_datetime(retry_after).timestamp() - now)
    except (TypeError, ValueError):
        return 0


def _instant(value):
    """An ISO-8601 time from the collector as epoch seconds, or None."""
    if not isinstance(value, str):
        return None
    try:
        return int(datetime.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return None


def _settled(state, change):
    """Store CHANGE unless the user unpaired or paired again while the push was out. Returns the result."""
    stats_pairing.update_state(lambda _: change, stats_pairing.pairing_of(state))
    return change["last_result"]
