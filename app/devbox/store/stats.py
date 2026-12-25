"""Local usage, cost and reliability numbers: the daily rollup behind GET /api/stats and `devbox stats`.

Nothing here leaves the machine. The sources:
- Each session's sidecar, sessions/<name>/stats.json, which the status hub keeps (`record`). It holds the
  tokens and cost the session's agent spent and the tool failures and subagents its hooks counted, split
  by UTC day. Hook signals go when an agent ends, so the sidecar is what outlives them; it moves into the
  archive with the session folder.
- history.jsonl for ended sessions (role, lifetime), and each session's event log for reliability events
  and merged PRs. Only an event's type, time, action, result and PR ref are read, never its text.
- The status hub's TickMeter, flushed to <state>/stats/perf.json.

The rollup, <state>/stats/daily.jsonl, has one row per UTC day of counters and histograms, each keyed by a
name and enum fields only (role, agent, model family, env type, event kind): the shape the telemetry
collector keys its rollups by. A closed day is computed once and kept; today is computed on every read.
"""
import bisect
import copy
import datetime
import json
import os
import threading
import time

from devbox.agents import usage
from devbox.store import devbox_store as store
from devbox.store import history, settings_registry, user_config

V = 1                # rollup and sidecar version: a row of another version is computed again
SIDECAR = "stats.json"
DIR = "stats"
MAX_SINCE = 400      # days the rollup keeps and a report may cover
MAX_CONVS = 20       # conversations a sidecar remembers the totals of
LIFETIME_EDGES = (300, 900, 1800, 3600, 7200, 14400, 28800, 86400, 172800, 604800)  # seconds
TICK_EDGES = (0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5)  # seconds
ROLES = ("pm", "worker")
AGENTS = ("claude", "codex")
ENV_TYPES = ("local", "ssh", "kubernetes")
FAMILIES = usage.FAMILIES + ("other",)
TOKEN_KINDS = ("input", "output", "read", "write")
ERROR_EVENTS = ("stop_failure", "stuck", "stalled", "ci_gave_up")
OPENED_ONLY = ("stuck", "stalled")  # logged again when cleared
SIGNAL_COUNTS = (("failures", "agent.tool_failures"), ("subagents", "agent.subagents"),
                 ("subagent_seconds", "agent.subagent_seconds"))

_lock = threading.Lock()  # report() runs on worker threads, maybe two at once


# The sidecar: kept by the status hub on its worker thread, the only writer.

def observation(status):
    """What the sidecar counts of a session STATUS, or None when it has no agent: the agent, and per
    conversation its usage by model and its hook counters."""
    agents = [a for a in status.get("agents") or [] if isinstance(a, dict)]
    if not agents:
        return None
    convs = {a["signals"]["session_id"]: _signal_counts(a["signals"]) for a in agents if _has_signals(a)}
    spent = _spent_models(status.get("usage"))
    if spent:
        convs.setdefault(_usage_conversation(agents), {})["models"] = spent
    newest = max(agents, key=lambda a: a.get("updated_at") or 0)
    return {"agent": _enum(newest.get("agent"), AGENTS, "unknown"), "convs": convs}


def _has_signals(agent):
    signals = agent.get("signals")
    return isinstance(signals, dict) and isinstance(signals.get("session_id"), str) and bool(signals["session_id"])


def _signal_counts(signals):
    subagents = signals.get("subagents") or {}
    return {"failures": _number((signals.get("failures") or {}).get("count")),
            "subagents": _number(subagents.get("done")), "subagent_seconds": _number(subagents.get("seconds"))}


def _spent_models(summary):
    """{model: token totals} of a usage summary. A helper older than per-model totals sends only the
    session's totals, which count as its last model's."""
    if not isinstance(summary, dict):
        return None
    models = summary.get("models")
    if isinstance(models, dict):
        return {m: dict(u["totals"]) for m, u in models.items() if isinstance(u, dict) and isinstance(u.get("totals"), dict)}
    if isinstance(summary.get("totals"), dict):
        return {str(summary.get("model") or ""): dict(summary["totals"])}
    return None


def _usage_conversation(agents):
    """The conversation usage.for_status summarizes: the newest Claude agent's."""
    claude = [a for a in agents if a.get("agent") == "claude"] or agents
    return str(max(claude, key=lambda a: a.get("updated_at") or 0).get("session_id") or "")


def record(name, seen, env_type, now=None):
    """Add what SEEN (an observation) gained over what NAME's sidecar last saw to the counts of NOW's
    UTC day, and save the sidecar. A conversation whose totals went down started again, so all it
    has counts."""
    path = os.path.join(store.session_dir(name), SIDECAR)
    now = time.time() if now is None else now
    car = _read_json(path)
    if car.get("v") != V:
        car = {"v": V, "convs": {}, "days": {}}
    car.update(agent=seen["agent"], env_type=_enum(env_type, ENV_TYPES, "other"))
    day = car["days"].setdefault(_day(now), {})
    for sid, counts in seen["convs"].items():
        before = car["convs"].get(sid) or {}
        if counts.get("models") is not None:
            _add_spend(day, before.get("models") or {}, counts["models"])
        _add_signal_counts(day, before, counts)
        car["convs"][sid] = {**before, **counts, "at": now}
    _trim(car)
    store._atomic_write(path, json.dumps(car, sort_keys=True, separators=(",", ":")), 0o600)


def _add_spend(day, before, after):
    for model, tokens in after.items():
        delta = _delta(before.get(model) or {}, tokens)
        if not any(delta.values()):
            continue
        family = usage.family(model)
        spent = day.setdefault("tokens", {}).setdefault(family, dict.fromkeys(TOKEN_KINDS, 0))
        for kind in ("input", "output", "read"):
            spent[kind] += delta.get(kind, 0)
        spent["write"] += delta.get("write_5m", 0) + delta.get("write_1h", 0)
        cost = usage.cost({model: delta})
        if cost:
            costs = day.setdefault("cost", {})
            costs[family] = round(costs.get(family, 0) + cost, 6)


def _delta(old, new):
    """NEW token totals less OLD; all of NEW when any of them went down (a new transcript)."""
    delta = {k: _number(v) - _number(old.get(k)) for k, v in new.items()}
    return {k: _number(v) for k, v in new.items()} if any(v < 0 for v in delta.values()) else delta


def _add_signal_counts(day, before, after):
    for key, _ in SIGNAL_COUNTS:
        gained = after.get(key, 0) - _number(before.get(key))
        if gained < 0:
            gained = after.get(key, 0)
        if gained:
            day[key] = round(day.get(key, 0) + gained, 3)


def _trim(car):
    newest = sorted(car["convs"].items(), key=lambda item: item[1].get("at") or 0)[-MAX_CONVS:]
    car["convs"] = dict(newest)
    days = sorted(d for d, counts in car["days"].items() if counts)[-MAX_SINCE:]
    car["days"] = {d: car["days"][d] for d in days}


# The status hub's tick meter.

class TickMeter:
    """Status-hub tick durations and failures per UTC day, in memory until flush() adds them to perf.json.
    observe() runs on the event loop and must not touch the disk."""

    def __init__(self):
        self._lock = threading.Lock()
        self._days = {}

    def observe(self, seconds, failed=False, now=None):
        with self._lock:
            day = self._days.setdefault(_day(now), _empty_perf())
            day["counts"][bisect.bisect_left(TICK_EDGES, seconds)] += 1
            day["failures"] += int(failed)

    def pending(self):
        """{day: {counts, failures}} not yet flushed."""
        with self._lock:
            return copy.deepcopy(self._days)

    def flush(self):
        """Add what is pending to perf.json. On a failure it stays pending, and the error is raised."""
        with self._lock:
            days, self._days = self._days, {}
        if not days:
            return
        try:
            with _lock:
                perf = _merged_perf(_read_json(_perf_path()), days)
                kept = sorted(perf)[-MAX_SINCE:]
                _write(_perf_path(), json.dumps({d: perf[d] for d in kept}, sort_keys=True))
        except BaseException:
            with self._lock:
                self._days = _merged_perf(self._days, days)
            raise


def _empty_perf():
    return {"counts": [0] * (len(TICK_EDGES) + 1), "failures": 0}


def _merged_perf(*sources):
    merged = {}
    for source in sources:
        for day, perf in source.items():
            if not (isinstance(perf, dict) and isinstance(perf.get("counts"), list) and len(perf["counts"]) == len(TICK_EDGES) + 1):
                continue
            into = merged.setdefault(day, _empty_perf())
            into["counts"] = [a + _number(b) for a, b in zip(into["counts"], perf["counts"])]
            into["failures"] += _number(perf.get("failures"))
    return merged


# The rollup.

def report(since=7, now=None, meter=None):
    """{since, days, summary} for the last SINCE UTC days, today included: the rollup rows, oldest first,
    and the numbers the CLI and the dashboard show. METER is the gateway's TickMeter, for what it has
    not flushed yet."""
    since = _since(since)
    now = time.time() if now is None else now
    days = [_day(now - i * 86400) for i in reversed(range(since))]
    rows = _rows(days, meter)
    return {"since": since, "days": rows, "summary": summarize(rows)}


def _since(value):
    try:
        since = int(value)
    except (TypeError, ValueError):
        raise ValueError("since must be a number of days") from None
    if not 1 <= since <= MAX_SINCE:
        raise ValueError("since must be from 1 to %d days" % MAX_SINCE)
    return since


def _rows(days, meter):
    """The rows for DAYS (the last one is today): kept closed days as they are, the others computed."""
    today = days[-1]
    with _lock:
        kept = {r["day"]: r for r in _read_rows() if r.get("v") == V and r.get("closed")}
        missing = [d for d in days if d not in kept]
        built = _build(missing, today, meter)
        kept.update(built)
        _write(_rows_path(), "".join(_line(kept[d]) for d in sorted(kept)[-MAX_SINCE:]))
    return [kept[d] for d in days]


def _build(days, today, meter):
    rows = {d: _Row(d) for d in days}
    if not rows:
        return {}
    start = _day_start(min(days))
    for entry in history._annotated(history.entries()):
        if (entry.get("ended_at") or 0) >= start:  # an ended session has nothing to add to a later day
            _count_archived(rows, entry)
    for name, role in _live_roles().items():
        folder = os.path.join(store.sessions_root(), name)
        _count_folder(rows, folder, name, role, _read_json(os.path.join(folder, SIDECAR)))
    _count_perf(rows, meter)
    return {d: row.json(closed=d < today) for d, row in rows.items()}


def _count_archived(rows, entry):
    folder = os.path.join(history.archive_dir(), entry["archive"])
    role = _enum(entry.get("kind"), ROLES, "worker")
    car = _read_json(os.path.join(folder, SIDECAR))
    row = rows.get(_day_of(entry.get("ended_at")))
    if row:
        _count_session(row, entry, folder, role, car)
        if not car:
            car = _backfill(folder, row.day)
    _count_folder(rows, folder, entry.get("name") or "", role, car)


def _count_session(row, entry, folder, role, car):
    """One ended session on the day it ended: its role, agent and env type, and its lifetime."""
    launched = _read_json(os.path.join(folder, "resume.json")) or _read_json(os.path.join(folder, "spawn.json"))
    agent = _enum(launched.get("agent") or car.get("agent"), AGENTS, "unknown")
    row.add("agent.session", 1, role=role, agent=agent, env_type=_enum(car.get("env_type"), ENV_TYPES + ("other",), "unknown"))
    started, ended = entry.get("started_at"), entry.get("ended_at")
    if isinstance(started, (int, float)) and isinstance(ended, (int, float)) and ended >= started:
        row.observe("agent.lifetime_seconds", LIFETIME_EDGES, ended - started, role=role)


def _backfill(folder, day):
    """A sidecar for a session that ended before sidecars existed: its last conversation's totals, all on
    the day it ended. {} when its transcript is gone or it was not a Claude session."""
    resume = _read_json(os.path.join(folder, "resume.json"))
    path = usage.transcript_path(resume) if resume.get("agent") == "claude" else None
    summary = usage.summarize(path, keep=False) if path else None
    spent = _spent_models(summary)
    if not spent:
        return {}
    counts = {}
    _add_spend(counts, {}, spent)
    return {"days": {day: counts}}


def _count_folder(rows, folder, name, role, car):
    _count_spend(rows, car, role)
    _count_events(rows, history._archived_events(folder), name, role)


def _count_spend(rows, car, role):
    for day, spent in (car.get("days") or {}).items():
        row = rows.get(day)
        if not (row and isinstance(spent, dict)):
            continue
        for family, tokens in (spent.get("tokens") or {}).items():
            for kind in TOKEN_KINDS:
                row.add("agent.tokens", _number(tokens.get(kind)), family=_enum(family, FAMILIES, "other"), role=role, kind=kind)
        for family, cost in (spent.get("cost") or {}).items():
            row.add("agent.cost_usd", _number(cost), family=_enum(family, FAMILIES, "other"), role=role)
        for key, metric in SIGNAL_COUNTS:
            row.add(metric, _number(spent.get(key)), role=role)


def _count_events(rows, records, name, role):
    """Reliability events and merged PRs in one session's log, by the day they happened. A child's events
    in its PM's log are the child's, so only `context_high` (logged for a child) is counted there."""
    merged = set()
    for record in records:
        row = rows.get(_day_of(record.get("at")))
        kind = record.get("type")
        if not row:
            continue
        if kind in ERROR_EVENTS and (kind not in OPENED_ONLY or record.get("action") == "opened"):
            row.add("error.event", 1, kind=kind)
        elif kind == "compact":
            row.add("agent.compact", 1, role=role)
        elif kind == "context_high":
            row.add("agent.context_high", 1)
        elif kind == "user_action" and _failed_action(record, name):
            row.add("error.user_action", 1, result=str(record["result"]).partition(":")[0])
        elif _merged_pr(record) and record["ref"].lower() not in merged:
            merged.add(record["ref"].lower())
            row.add("pr.merged", 1, role=role)


def _failed_action(record, name):
    """A failed or refused user action, counted in its target's log only (a PM's routed copy is the same action)."""
    result, target = record.get("result"), str(record.get("target") or "").partition(":")[0]
    return isinstance(result, str) and result.startswith(("failed", "refused")) and target in ("", name)


def _merged_pr(record):
    return record.get("type") == "pr" and record.get("to") == "merged" and not record.get("child") and isinstance(record.get("ref"), str)


def _live_roles():
    """{name: role} of every session folder not yet archived: a PM is one another session links to."""
    try:
        names = [n for n in os.listdir(store.sessions_root()) if store.valid_name(n)]
    except OSError:
        return {}
    metas = {}
    for name in names:
        try:
            metas[name] = store.read_meta(name)
        except (OSError, ValueError):
            metas[name] = {}
    parents = {store.parent_session(m) for m in metas.values() if m.get("parent_uid") != store.GONE_UID}
    return {n: "pm" if n in parents else "worker" for n in names}


def _count_perf(rows, meter):
    perf = _merged_perf(_read_json(_perf_path()), meter.pending() if meter else {})
    for day, row in rows.items():
        if day in perf:
            row.observe("perf.status_tick_seconds", TICK_EDGES, counts=perf[day]["counts"])
            row.add("error.status_tick", perf[day]["failures"])


class _Row:
    """One day's counters and histograms, keyed by (name, fields)."""

    def __init__(self, day):
        self.day = day
        self.counters, self.histograms = {}, {}

    def add(self, name, value, **fields):
        key = (name, tuple(sorted(fields.items())))
        self.counters[key] = self.counters.get(key, 0) + value

    def observe(self, name, edges, value=None, counts=None, **fields):
        key = (name, tuple(sorted(fields.items())))
        found = self.histograms.setdefault(key, (edges, [0] * (len(edges) + 1)))[1]
        if counts is None:
            found[bisect.bisect_left(edges, value)] += 1
        else:
            found[:] = [a + b for a, b in zip(found, counts)]

    def json(self, closed):
        counters = [{"name": n, "fields": dict(f), "value": round(v, 6)} for (n, f), v in sorted(self.counters.items()) if v]
        histograms = [{"name": n, "fields": dict(f), "edges": list(e), "counts": c}
                      for (n, f), (e, c) in sorted(self.histograms.items()) if any(c)]
        return {"day": self.day, "v": V, "closed": closed, "counters": counters, "histograms": histograms}


# The summary.

def summarize(rows):
    """The numbers `devbox stats` and the dashboard show, from rollup ROWS."""
    total = _Totals(rows)
    sessions = total.sum("agent.session")
    merged = total.sum("pr.merged")
    cost = total.sum("agent.cost_usd")
    lifetime = total.histogram("agent.lifetime_seconds")
    tick = total.histogram("perf.status_tick_seconds")
    counts = {**{k: total.sum("error.event", kind=k) for k in ERROR_EVENTS},
              "user_action_failed": total.sum("error.user_action"), "tool_failures": total.sum("agent.tool_failures"),
              "compactions": total.sum("agent.compact"), "context_high": total.sum("agent.context_high")}
    return {
        "sessions": {"total": sessions, "by_role": total.by("agent.session", "role"), "by_agent": total.by("agent.session", "agent"),
                     "by_env_type": total.by("agent.session", "env_type"),
                     "lifetime_seconds": {"p50": percentile(LIFETIME_EDGES, lifetime, 0.5), "p90": percentile(LIFETIME_EDGES, lifetime, 0.9)},
                     "prs_merged": merged},
        "cost": {"usd": round(cost, 4), "by_family": _rounded(total.by("agent.cost_usd", "family")),
                 "by_role": _rounded(total.by("agent.cost_usd", "role")),
                 "per_merged_pr": round(cost / merged, 4) if merged else None,
                 "tokens": {f: {k: total.sum("agent.tokens", family=f, kind=k) for k in TOKEN_KINDS}
                            for f in total.by("agent.tokens", "family")}},
        "reliability": {"sessions": sessions, "counts": counts,
                        "per_100_sessions": {k: round(v * 100 / sessions, 1) if sessions else None for k, v in counts.items()},
                        "tick": {"count": sum(tick), "p50": percentile(TICK_EDGES, tick, 0.5), "p95": percentile(TICK_EDGES, tick, 0.95),
                                 "failures": total.sum("error.status_tick")}},
        "per_day": [_day_summary(row) for row in rows],
    }


def _day_summary(row):
    total = _Totals([row])
    return {"day": row["day"], "sessions": total.sum("agent.session"), "prs_merged": total.sum("pr.merged"),
            "cost_usd": round(total.sum("agent.cost_usd"), 4),
            "cost_by_role": _rounded(total.by("agent.cost_usd", "role")),
            "tokens": total.sum("agent.tokens"), "errors": total.sum("error.event") + total.sum("error.user_action")}


class _Totals:
    """Counters and histograms summed over rows."""

    def __init__(self, rows):
        self.counters = [c for row in rows for c in row["counters"]]
        self.histograms = [h for row in rows for h in row["histograms"]]

    def sum(self, name, **fields):
        return sum(c["value"] for c in self.counters if c["name"] == name and _matches(c["fields"], fields))

    def by(self, name, field):
        found = {}
        for c in self.counters:
            if c["name"] == name and field in c["fields"]:
                found[c["fields"][field]] = found.get(c["fields"][field], 0) + c["value"]
        return found

    def histogram(self, name):
        found = None
        for h in self.histograms:
            if h["name"] == name:
                found = [a + b for a, b in zip(found, h["counts"])] if found else list(h["counts"])
        return found or []


def _matches(fields, wanted):
    return all(fields.get(k) == v for k, v in wanted.items())


def _rounded(values):
    return {k: round(v, 4) for k, v in values.items()}


def percentile(edges, counts, q):
    """The Qth quantile of a histogram, interpolated inside its bucket; the top (open) bucket gives its lower
    edge. None for an empty one."""
    total = sum(counts)
    if not total:
        return None
    rank, seen = q * total, 0
    for i, n in enumerate(counts):
        if n and seen + n >= rank:
            if i == len(edges):
                return edges[-1]
            low = edges[i - 1] if i else 0
            return round(low + (edges[i] - low) * (rank - seen) / n, 3)
        seen += n
    return edges[-1]


# Files and small helpers.

def _dir():
    path = os.path.join(store.state_dir(), DIR)
    os.makedirs(path, mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def _rows_path():
    return os.path.join(_dir(), "daily.jsonl")


def _perf_path():
    return os.path.join(_dir(), "perf.json")


def _write(path, text):
    store._atomic_write(path, text, 0o600)


def _line(row):
    return json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n"


def _read_rows():
    try:
        with open(_rows_path()) as f:
            lines = f.readlines()
    except OSError:
        return []
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and isinstance(row.get("day"), str):
            rows.append(row)
    return rows


def _read_json(path):
    try:
        with open(path) as f:
            found = json.load(f)
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _day(now=None):
    return datetime.datetime.fromtimestamp(time.time() if now is None else now, datetime.timezone.utc).date().isoformat()


def _day_of(stamp):
    return _day(stamp) if isinstance(stamp, (int, float)) and not isinstance(stamp, bool) else None


def _day_start(day):
    return datetime.datetime.fromisoformat(day).replace(tzinfo=datetime.timezone.utc).timestamp()


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else 0


def _enum(value, allowed, fallback):
    return value if value in allowed else fallback


# Consent: one decision, off by default, that every part of telemetry reads.

CONSENT_FILE = "consent.json"


def telemetry_consent(env=None):
    """{enabled, source, locked}. First match wins: DO_NOT_TRACK=1, DEVBOX_TELEMETRY, [telemetry] enabled
    when locked, the stored Send choice, off. SOURCE names the winner so the UI can say who set it."""
    env = os.environ if env is None else env
    locked = settings_registry.telemetry_locked()
    if (env.get("DO_NOT_TRACK") or "").strip() == "1":
        return {"enabled": False, "source": "DO_NOT_TRACK", "locked": locked}
    found = settings_registry.resolve("telemetry.enabled", env)
    if found["source"] == "env":
        return {"enabled": found["value"], "source": found["env"], "locked": locked}
    if locked:  # the lock makes config.toml's value final, whatever local.toml says
        return {"enabled": _config_enabled(), "source": "config.toml", "locked": True}
    stored = _read_json(_consent_path())
    if isinstance(stored, dict) and isinstance(stored.get("enabled"), bool):
        return {"enabled": stored["enabled"], "source": "consent.json", "locked": locked}
    return {"enabled": False, "source": "default", "locked": locked}


def _config_enabled():
    return any(raw is True for raw, file in user_config.lookup("telemetry", "enabled") if file == "config.toml")


def set_consent(enabled, env=None):
    """Store the Send choice. Raises ValueError when DO_NOT_TRACK, DEVBOX_TELEMETRY or a lock decides.
    Turning it off deletes the buffer, whoever turned it off."""
    current = telemetry_consent(env)
    if current["source"] not in ("consent.json", "default"):
        raise ValueError("telemetry is set by %s; change it where that is set" % current["source"])
    _write(_consent_path(), json.dumps({"enabled": bool(enabled), "decided_at": int(time.time())}))
    if not enabled:
        drop_buffer()
    return telemetry_consent(env)


def drop_buffer():
    """Delete <state>/stats/buffer*: what is queued to send. Nothing queues yet, so this may find nothing."""
    base = _dir()
    for name in os.listdir(base):
        if name.startswith("buffer"):
            try:
                os.unlink(os.path.join(base, name))
            except OSError:
                pass


def _consent_path():
    return os.path.join(_dir(), CONSENT_FILE)
