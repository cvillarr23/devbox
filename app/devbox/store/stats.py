"""Local usage, cost and reliability numbers: the daily rollup behind GET /api/stats and `devbox stats`.

Nothing here leaves the machine. The sources:
- Each session's sidecar, sessions/<name>/stats.json, which the status hub keeps (`record`). It holds the
  tokens and cost the session's agent spent and the tool failures, subagents and turns its hooks counted,
  split by UTC day. Hook signals go when an agent ends, so the sidecar is what outlives them; it moves into the
  archive with the session folder.
- history.jsonl for ended sessions (role, lifetime), and each session's event log for reliability events
  and merged PRs. Only an event's type, time, action, result, PR ref and API error type are read, never its
  text.
- The status hub's TickMeter, flushed to <state>/stats/perf.json.

The rollup, <state>/stats/daily.jsonl, has one row per UTC day of counters and histograms, each keyed by a
name and enum fields (role, agent, model family, env type, event kind): the shape the telemetry
collector keys its rollups by. Two things are kept here that never leave the machine: a private skill's own
name in `agent.skill`, and the id of a provider's or other non-Claude model in the `model` field of
`agent.tokens` and `agent.cost_usd` (with `price` on tokens that have no cost). telemetry_scrub.public_row
takes both out of a row before it is sent. A closed day is computed once and kept; today is computed on
every read.
"""
import bisect
import copy
import datetime
import json
import math
import os
import re
import threading
import time

from devbox import hook_signals, usage
from devbox.store import devbox_store as store
from devbox.store import history, settings_registry, telemetry_catalog, telemetry_scrub, user_config

V = 1                # rollup and sidecar version: a row of another version is computed again
SIDECAR = "stats.json"
DIR = "stats"
MAX_SINCE = 400      # days the rollup keeps and a report may cover
MAX_ROWS_BYTES = 5 * 1024 * 1024  # daily.jsonl: the oldest closed days go first past this
MAX_ROW_ITEMS = 2000  # counters and histograms in one row, the cap the collector's push has too
MAX_EXCEPTIONS = 50  # distinct error.exception counters one day holds; more are counted as dropped{cap}
MAX_PRIVATE_SKILLS = 50  # distinct agent.skill counters of private skills one day holds; more count as other
MAX_MODELS = 50      # distinct model ids one day holds, in a sidecar and in a row; more count as other
MODEL_ID = re.compile(r"[A-Za-z0-9_.:/@+\[\]-]{1,100}")  # a model id as this install keeps it
MAX_LIVE_KEYS = 2000  # distinct counters and histograms the gateway holds for one day
LIVE_FILE = "live.json"
MAX_SPOOLED = 500  # counters taken from one session at once
UI_EVENTS = ("ui.feature", "error.exception", "perf.terminal_switch_seconds", "perf.ws_reconnect")  # the events the dashboard may report, one count each
MAX_CONVS = 20       # conversations a sidecar remembers the totals of
LIFETIME_EDGES = (300, 900, 1800, 3600, 7200, 14400, 28800, 86400, 172800, 604800)  # seconds
TICK_EDGES = (0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5)  # seconds
SPAWN_EDGES = telemetry_catalog.SPAWN_EDGES
TERMINAL_SWITCH_EDGES = telemetry_catalog.TERMINAL_SWITCH_EDGES
ROLES = ("pm", "worker")
AGENTS = ("claude", "codex", "pi")
ENV_TYPES = ("local", "ssh", "kubernetes")
FAMILIES = usage.FAMILIES + ("other",)
EFFORTS = ("off", "minimal", "low", "medium", "high", "xhigh", "max", "default")  # spawn.EFFORTS, then default
PROVIDERS = ("openrouter", "claude_bridge", "anthropic", "openai", "other", "unknown")
TOKEN_KINDS = ("input", "output", "read", "write")
ERROR_EVENTS = ("stop_failure", "stuck", "stalled", "ci_gave_up")
OPENED_ONLY = ("stuck", "stalled")  # logged again when cleared
# The API error types a StopFailure hook names; any other is counted as other.
API_ERRORS = ("rate_limit", "authentication_failed", "oauth_org_not_allowed", "account_on_hold", "billing_error",
              "invalid_request", "model_not_found", "server_error", "max_output_tokens", "cloud_credential_error",
              "unknown")
SIGNAL_COUNTS = (("failures", "agent.tool_failures"), ("subagents", "agent.subagents"),
                 ("subagent_seconds", "agent.subagent_seconds"))
# The hooks' turn totals, kept per day in the sidecar like SIGNAL_COUNTS, and counted once per ended session.
TURN_COUNTS = (("prompts", "agent.prompts", telemetry_catalog.TURN_EDGES),
               ("answers", "agent.answers", telemetry_catalog.TURN_EDGES),
               ("idle_seconds", "agent.idle_seconds", telemetry_catalog.TURN_SECONDS_EDGES),
               ("waiting_seconds", "agent.waiting_seconds", telemetry_catalog.TURN_SECONDS_EDGES))

_lock = threading.Lock()  # report() runs on worker threads, maybe two at once
_live_lock = threading.Lock()  # held only for dict updates: count() never waits on a file
_live = {}  # day -> {"c": {key: value}, "h": {key: (edges, counts)}}, key = (name, sorted fields)
_live_dirty = False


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
        conversation = convs.setdefault(_usage_conversation(agents), {})
        conversation["models"] = spent
        conversation.update(_pricing_seen(status, agents))
        costs = _recorded_costs(status)
        if costs:
            conversation["costs"] = costs
    newest = max(agents, key=lambda a: a.get("updated_at") or 0)
    return {"agent": _enum(newest.get("agent"), AGENTS, "unknown"), "convs": convs}


def _recorded_costs(status):
    """Pi's recorded cost per model in STATUS's usage summary; other harnesses price from lists or plans."""
    summary = status.get("usage")
    if not isinstance(summary, dict) or summary.get("agent") != "pi":
        return {}
    models = summary.get("models")
    if not isinstance(models, dict):
        return {}
    found = {}
    for model, entry in models.items():
        value = entry.get("cost") if isinstance(entry, dict) else None
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            found[str(model)] = float(value)
    return found


def _pricing_seen(status, agents):
    """What prices the usage in STATUS: on a provider its `billing` and each model's price, else `codex` for a
    Codex plan, whose models have no price. Nothing for Claude's own list prices."""
    provider = status.get("provider")
    if isinstance(provider, dict):
        models = (status.get("usage") or {}).get("models") or {}
        return {"billing": str(provider.get("billing") or "none"),
                "prices": {m: u.get("price") for m, u in models.items() if isinstance(u, dict)}}
    if (status.get("usage") or {}).get("agent") == "pi":
        return {"billing": "recorded"}
    newest = _usage_agent(agents)
    return {"billing": "codex"} if newest.get("agent") == "codex" else {}


def _has_signals(agent):
    signals = agent.get("signals")
    return isinstance(signals, dict) and isinstance(signals.get("session_id"), str) and bool(signals["session_id"])


def _signal_counts(signals):
    subagents = signals.get("subagents") or {}
    counts = {"failures": _number((signals.get("failures") or {}).get("count")),
              "subagents": _number(subagents.get("done")), "subagent_seconds": _number(subagents.get("seconds"))}
    by = _failures_by((signals.get("failures") or {}).get("by"))
    if by:  # a helper older than the breakdown sends none
        counts["failures_by"] = by
    counts.update(_refusal_counts(signals.get("refusals") or {}))
    if isinstance(signals.get("turns"), dict):  # a helper older than turn counts sends none
        counts.update({key: _number(signals["turns"].get(key)) for key, _, _ in TURN_COUNTS})
    return counts


def _failures_by(by):
    """{"tool/cause": count} from a helper's BY, its keys held to the fixed lists so no other name is stored."""
    found = {}
    for key, count in _items(by):
        tool, _, cause = str(key).partition("/")
        key = hook_signals.failure_key(tool, cause)
        found[key] = found.get(key, 0) + _number(count)
    return found


def _refusal_counts(refusals):
    """{refusals, refusals_by} from a helper's REFUSALS, or {} when it sends none. Tool names are held to the
    fixed list, and the total is their sum."""
    by = {}
    for tool, count in _items(refusals.get("by")):
        tool = tool if tool in hook_signals.TOOLS else "other"
        by[tool] = by.get(tool, 0) + _number(count)
    return {"refusals": sum(by.values()), "refusals_by": by} if by else {}


def _items(value):
    return value.items() if isinstance(value, dict) else ()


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
    return str(_usage_agent(agents).get("session_id") or "")


def _usage_agent(agents):
    """The agent usage.for_status summarizes: the newest Claude one."""
    claude = [a for a in agents if a.get("agent") == "claude"] or agents
    return max(claude, key=lambda a: a.get("updated_at") or 0)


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
    car["turns"] = car.get("turns") or any("prompts" in counts for counts in seen["convs"].values())
    day = car["days"].setdefault(_day(now), {})
    for sid, counts in seen["convs"].items():
        before = car["convs"].get(sid) or {}
        if counts.get("models") is not None:
            after_costs = counts.get("costs") if "costs" in counts else before.get("costs")
            _add_spend(day, before.get("models") or {}, counts["models"], counts.get("billing"),
                       counts.get("prices"), before_costs=before.get("costs") or {}, costs=after_costs or {})
            _price_backlog(car, counts.get("prices") or {})
        _add_breakdown(day, before, counts, "failures", "failures_by")
        _add_breakdown(day, before, counts, "refusals", "refusals_by")
        _add_signal_counts(day, before, counts)
        car["convs"][sid] = {**before, **counts, "at": now}
    _trim(car)
    store._atomic_write(path, json.dumps(car, sort_keys=True, separators=(",", ":")), 0o600)


def _add_spend(day, before, after, billing=None, prices=None, before_costs=None, costs=None):
    """Add what the model totals AFTER gained over BEFORE to DAY. BILLING is None for Claude's own list prices,
    "codex" for a Codex plan, "recorded" for Pi's own per-message cost in COSTS, else how the provider bills,
    with its PRICES by model."""
    for model, tokens in after.items():
        delta = _delta(before.get(model) or {}, tokens)
        recorded = _cost_delta(model, before_costs or {}, costs or {}) if billing == "recorded" else None
        if not any(delta.values()) and not recorded:
            continue
        family = usage.family(model)
        spent = day.setdefault("tokens", {}).setdefault(family, dict.fromkeys(TOKEN_KINDS, 0))
        _add_kinds(spent, delta)
        price = (prices or {}).get(model)
        cost = recorded if billing == "recorded" else _cost_of(model, delta, billing, price)
        if cost:
            _add_cost(day.setdefault("cost", {}), family, cost)
        if billing not in (None, "codex") or family == "other":
            _add_named(day, model, family, delta, cost, billing, price)


def _cost_delta(model, before, after):
    """Pi's recorded cost AFTER less BEFORE for MODEL, all of AFTER when it went down (a new transcript)."""
    if model not in after:
        return None
    old, new = before.get(model), after.get(model)
    if not isinstance(new, (int, float)) or isinstance(new, bool):
        return None
    if isinstance(old, (int, float)) and not isinstance(old, bool) and new >= old:
        return round(new - old, 6)
    return round(float(new), 6)


def _cost_of(model, delta, billing, price):
    """What DELTA cost in US dollars, or None without a price. Claude's list never prices a provider's model."""
    if billing is None:
        return usage.cost({model: delta})
    if not price:
        return None
    return sum(delta.get(field, 0) * price[field] for field in price) / 1_000_000


def _add_named(day, model, family, delta, cost, billing, price):
    """The same spend under the model's own id. Tokens of a per-token model whose price isn't read yet are kept
    by kind, so that _price_backlog can price them."""
    models = day.setdefault("models", {})
    name = model if MODEL_ID.fullmatch(model) else telemetry_scrub.OTHER
    if name not in models and len(models) >= MAX_MODELS:
        name = telemetry_scrub.OTHER
    entry = models.setdefault(name, {"family": family, "tokens": dict.fromkeys(TOKEN_KINDS, 0)})
    _add_kinds(entry["tokens"], delta)
    if cost:
        _add_cost(entry, "cost", cost)
    if billing in ("codex", "subscription", "none") or (billing == "recorded" and cost == 0):
        entry["none"] = True
    elif billing == "recorded":
        if cost is None:
            entry.setdefault("unpriced", {})
    elif billing == "per_token" and not price:
        waiting = entry.setdefault("unpriced", {}).setdefault(model, {})
        for field, tokens in delta.items():
            waiting[field] = waiting.get(field, 0) + tokens
    elif billing is None and cost is None:
        entry.setdefault("unpriced", {})


def _price_backlog(car, prices):
    """Price the tokens in CAR that were counted before their provider's model list was read."""
    for day in car["days"].values():
        for entry in (day.get("models") or {}).values():
            waiting = entry.get("unpriced") or {}
            for model in [m for m in waiting if prices.get(m)]:
                cost = _cost_of(model, waiting.pop(model), "per_token", prices[model])
                _add_cost(entry, "cost", cost)
                _add_cost(day.setdefault("cost", {}), entry["family"], cost)
                if not waiting:
                    del entry["unpriced"]


def _add_kinds(into, delta):
    for kind in ("input", "output", "read"):
        into[kind] += delta.get(kind, 0)
    into["write"] += delta.get("write_5m", 0) + delta.get("write_1h", 0)


def _add_cost(into, key, cost):
    into[key] = round(into.get(key, 0) + cost, 6)


def _delta(old, new):
    """NEW token totals less OLD; all of NEW when any of them went down (a new transcript)."""
    delta = {k: _number(v) - _number(old.get(k)) for k, v in new.items()}
    return {k: _number(v) for k, v in new.items()} if any(v < 0 for v in delta.values()) else delta


def _add_signal_counts(day, before, after):
    for key in [k for k, _ in SIGNAL_COUNTS] + [k for k, _, _ in TURN_COUNTS]:
        gained = after.get(key, 0) - _number(before.get(key))
        if gained < 0:
            gained = after.get(key, 0)
        if gained:
            day[key] = round(day.get(key, 0) + gained, 3)


def _add_breakdown(day, before, after, total, breakdown):
    """Add to DAY what each key of BREAKDOWN gained. The keys start again together with their TOTAL, so
    the breakdown never passes it."""
    old = before.get(breakdown) or {}
    if after.get(total, 0) < _number(before.get(total)):
        old = {}
    for key, count in (after.get(breakdown) or {}).items():
        gained = count - _number(old.get(key))
        if gained > 0:
            by = day.setdefault(breakdown, {})
            by[key] = by.get(key, 0) + gained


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
        pending = _live_days_before(today)
        _drop_late([d for d in pending if d in kept], today)
        missing = [d for d in days if d not in kept]
        built = _build(missing + [d for d in pending if d not in kept and d not in missing], today, meter)
        _fold_live([d for d in built if d < today])
        kept.update(built)
        _write(_rows_path(), _rows_text(kept, today))
    return [kept[d] for d in days]


def _rows_text(kept, today):
    """The lines daily.jsonl keeps: the last MAX_SINCE days, fewer when they pass MAX_ROWS_BYTES. The
    oldest closed days go first, and each is counted as dropped."""
    lines = {d: _line(kept[d]) for d in sorted(kept)[-MAX_SINCE:]}
    cut = 0
    while sum(map(len, lines.values())) > MAX_ROWS_BYTES and min(lines) < today:
        del lines[min(lines)]
        cut += 1
    if cut:
        _drop("cap", cut, today)
    return "".join(lines[d] for d in sorted(lines))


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
    _merge_live(rows)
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
    """One ended session on the day it ended: its role, agent, env type, model family and effort, and its lifetime."""
    launched = store.read_launch(folder)
    agent = _enum(launched["agent"] or car.get("agent"), AGENTS, "unknown")
    row.add("agent.session", 1, role=role, agent=agent, env_type=_enum(car.get("env_type"), ENV_TYPES + ("other",), "unknown"),
            **_model_fields(agent, car, launched))
    started, ended = entry.get("started_at"), entry.get("ended_at")
    if isinstance(started, (int, float)) and isinstance(ended, (int, float)) and ended >= started:
        row.observe("agent.lifetime_seconds", LIFETIME_EDGES, ended - started, role=role)
    if car.get("turns"):
        _observe_turns(row, car, role)


def _observe_turns(row, car, role):
    """The session's turn totals over all its days. Only a session whose hooks counted turns has any: an
    older one would count as a session nobody prompted."""
    days = [d for d in (car.get("days") or {}).values() if isinstance(d, dict)]
    for key, metric, edges in TURN_COUNTS:
        row.observe(metric, edges, sum(_number(d.get(key)) for d in days), role=role)


def _model_fields(agent, car, launched):
    """The family, effort and provider kind a session counts under. A session no agent ran in used no model,
    so it has none of them."""
    if agent == "unknown":
        return {}
    return {"family": _session_family(agent, car, launched), "effort": _enum(launched["effort"], EFFORTS, "default"),
            "provider": _enum(launched.get("provider_kind"), PROVIDERS, "unknown")}


def _session_family(agent, car, launched):
    """The family a session ran on: the one it spent the most tokens with, else its launch model's."""
    spent = {}
    for counts in (car.get("days") or {}).values():
        for family, tokens in ((counts.get("tokens") if isinstance(counts, dict) else None) or {}).items():
            spent[family] = spent.get(family, 0) + sum(_number(v) for v in (tokens or {}).values())
    if any(spent.values()):
        return _enum(max(spent, key=spent.get), FAMILIES, "other")
    return launch_family(agent, launched["model"])


def launch_family(agent, model):
    """The family of the MODEL an AGENT was launched with. Claude Code started without a model still runs a Claude one."""
    return "claude" if agent == "claude" and not model else usage.family(model)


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
    provider = _enum(store.read_launch(folder).get("provider_kind"), PROVIDERS, "unknown")
    _count_spend(rows, car, role, provider)
    _count_events(rows, history._archived_events(folder), name, role)


def _count_spend(rows, car, role, provider="unknown"):
    for day, spent in (car.get("days") or {}).items():
        row = rows.get(day)
        if not (row and isinstance(spent, dict)):
            continue
        _count_models(row, spent, role, provider)
        for key, metric in SIGNAL_COUNTS:
            row.add(metric, _number(spent.get(key)), role=role)
        for key, count in _failures_by(spent.get("failures_by")).items():
            tool, _, cause = key.partition("/")
            row.add("error.tool_failure", count, tool=tool, cause=cause)
        for tool, count in _refusal_counts({"by": spent.get("refusals_by")}).get("refusals_by", {}).items():
            row.add("error.tool_refusal", count, tool=tool)


def _count_models(row, spent, role, provider="unknown"):
    """A day's tokens and cost into ROW: each named model's under its id, the rest of its family's without one."""
    named = spent.get("models") or {}
    for family, tokens in (spent.get("tokens") or {}).items():
        mine = [e["tokens"] for e in named.values() if e.get("family") == family]
        for kind in TOKEN_KINDS:
            rest = _number(tokens.get(kind)) - sum(_number(t.get(kind)) for t in mine)
            row.add("agent.tokens", rest, family=_enum(family, FAMILIES, "other"), role=role, kind=kind,
                    provider=_enum(provider, PROVIDERS, "unknown"))
    for family, cost in (spent.get("cost") or {}).items():
        mine = sum(_number(e.get("cost")) for e in named.values() if e.get("family") == family)
        rest = round(_number(cost) - mine, 6)
        row.add("agent.cost_usd", max(rest, 0), family=_enum(family, FAMILIES, "other"), role=role,
                provider=_enum(provider, PROVIDERS, "unknown"))
    for name, entry in named.items():
        _count_model(row, name, entry, role, provider)


def _count_model(row, name, entry, role, provider="unknown"):
    fields = {"family": _enum(entry.get("family"), FAMILIES, "other"), "role": role,
              "provider": _enum(provider, PROVIDERS, "unknown"), **row.model_field(name)}
    state = "unknown" if "unpriced" in entry else "none" if entry.get("none") else None
    for kind in TOKEN_KINDS:
        row.add("agent.tokens", _number(entry["tokens"].get(kind)), kind=kind, **fields, **({"price": state} if state else {}))
    row.add("agent.cost_usd", _number(entry.get("cost")), **fields)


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
            if kind == "stop_failure":
                row.add("error.stop_failure", 1, error=_enum(record.get("error"), API_ERRORS, "other"))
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
    return roles(metas)


def roles(metas):
    """{name: role} of the sessions whose METAS ({name: meta}) are given: a PM is one another session links to."""
    parents = {store.parent_session(m) for m in metas.values() if m.get("parent_uid") != store.GONE_UID}
    return {n: "pm" if n in parents else "worker" for n in metas}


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
        self.models = set()

    def model_field(self, name):
        """{model: NAME}, or nothing for `other` and for a name past the MAX_MODELS this row already holds."""
        if name == telemetry_scrub.OTHER or (name not in self.models and len(self.models) >= MAX_MODELS):
            return {}
        self.models.add(name)
        return {"model": name}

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
        counters, histograms = self._within_cap(counters, histograms)
        return {"day": self.day, "v": V, "closed": closed, "counters": counters, "histograms": histograms}

    @staticmethod
    def _within_cap(counters, histograms):
        """The items, cut to MAX_ROW_ITEMS with the cut counted as telemetry.dropped{cap} in the row itself."""
        cut = len(counters) + len(histograms) - MAX_ROW_ITEMS
        if cut <= 0:
            return counters, histograms
        histograms = histograms[:MAX_ROW_ITEMS - 1]
        kept = [c for c in counters[:MAX_ROW_ITEMS - 1 - len(histograms)] if c["name"] != "telemetry.dropped"
                or c["fields"] != {"reason": "cap"}]
        return kept + [{"name": "telemetry.dropped", "fields": {"reason": "cap"}, "value": cut + 1}], histograms


# The summary.

def summarize(rows):
    """The numbers `devbox stats` and the dashboard show, from rollup ROWS."""
    total = _Totals(rows)
    spend = _Totals([_by_model_label(row) for row in rows])
    sessions = total.sum("agent.session")
    merged = total.sum("pr.merged")
    cost = total.sum("agent.cost_usd")
    lifetime = total.histogram("agent.lifetime_seconds")
    tick = total.histogram("perf.status_tick_seconds")
    counts = {**{k: total.sum("error.event", kind=k) for k in ERROR_EVENTS},
              "user_action_failed": total.sum("error.user_action"), "tool_failures": total.sum("agent.tool_failures"),
              "tool_refusals": total.sum("error.tool_refusal"),
              "compactions": total.sum("agent.compact"), "context_high": total.sum("agent.context_high")}
    return {
        "sessions": {"total": sessions, "by_role": total.by("agent.session", "role"), "by_agent": total.by("agent.session", "agent"),
                     "by_env_type": total.by("agent.session", "env_type"),
                     "by_family_effort": total.nested("agent.session", "family", "effort"),
                     "lifetime_seconds": {"p50": percentile(LIFETIME_EDGES, lifetime, 0.5), "p90": percentile(LIFETIME_EDGES, lifetime, 0.9)},
                     "prs_merged": merged},
        "cost": {"usd": round(cost, 4), "by_family": _rounded(spend.by("agent.cost_usd", "family")),
                 "by_role": _rounded(total.by("agent.cost_usd", "role")),
                 "by_family_role": {f: _rounded(r) for f, r in spend.nested("agent.cost_usd", "family", "role").items()},
                 "per_merged_pr": round(cost / merged, 4) if merged else None,
                 "tokens": {f: {k: spend.sum("agent.tokens", family=f, kind=k) for k in TOKEN_KINDS}
                            for f in spend.by("agent.tokens", "family")},
                 "unpriced": _unpriced(spend)},
        "reliability": {"sessions": sessions, "counts": counts,
                        "per_100_sessions": {k: round(v * 100 / sessions, 1) if sessions else None for k, v in counts.items()},
                        "stop_failures": _filled(total.by("error.stop_failure", "error"), counts["stop_failure"]),
                        "tool_failures": {f"by_{field}": _filled(total.by("error.tool_failure", field), counts["tool_failures"])
                                          for field in ("tool", "cause")},
                        "tool_refusals": {"by_tool": total.by("error.tool_refusal", "tool")},
                        "exceptions": total.nested("error.exception", "source", "exc_type"),
                        "tick": {"count": sum(tick), "p50": percentile(TICK_EDGES, tick, 0.5), "p95": percentile(TICK_EDGES, tick, 0.95),
                                 "failures": total.sum("error.status_tick")}},
        "skills": total.by("agent.skill", "skill"),
        "perf": {"spawn": _latency(total, "perf.spawn_seconds", SPAWN_EDGES),
                 "terminal_switch": _latency(total, "perf.terminal_switch_seconds", TERMINAL_SWITCH_EDGES)},
        "usage": {"ui": total.by("ui.feature", "feature"), "cli": total.by("cli.command", "command"),
                  "mcp": total.by("mcp.tool", "tool")},
        "per_day": [_day_summary(row) for row in rows],
    }


def _by_model_label(row):
    """ROW with each counter that names a model listed under it in place of its family."""
    counters = [{**c, "fields": {**c["fields"], "family": c["fields"]["model"]}} if "model" in c["fields"] else c
                for c in row["counters"]]
    return {"counters": counters, "histograms": []}


def _unpriced(spend):
    """{label: "unknown" or "none"} for each model with tokens that have no cost: its price isn't known, or its
    provider or plan bills none per token. `unknown` wins."""
    found = {}
    for c in spend.counters:
        state = c["fields"].get("price")
        if state and found.get(c["fields"]["family"]) != "unknown":
            found[c["fields"]["family"]] = state
    return found


def _filled(by, total):
    """BY with what it leaves of TOTAL counted as other: rows kept from before the breakdown, older helpers
    and older installs counted only the total."""
    missing = total - sum(by.values())
    return {**by, "other": by.get("other", 0) + missing} if missing > 0 else by


def _latency(total, name, edges):
    """{env_type: {count, p50, p95}} for histogram NAME."""
    return {env: {"count": sum(counts), "p50": percentile(edges, counts, 0.5), "p95": percentile(edges, counts, 0.95)}
            for env, counts in total.histograms_by(name, "env_type").items()}


def reliability_by_version(groups):
    """{version: {sessions, counts, per_100_sessions}} from GROUPS, a {version: [rows]} of the rows each devbox
    version produced; rows with no known version are under "unknown"."""
    found = {}
    for version, rows in groups.items():
        total = _Totals(rows)
        sessions = total.sum("agent.session")
        counts = {**{k: total.sum("error.event", kind=k) for k in ERROR_EVENTS},
                  "user_action_failed": total.sum("error.user_action"), "exceptions": total.sum("error.exception")}
        if not sessions and not any(counts.values()):
            continue
        found[version] = {"sessions": sessions, "counts": counts,
                          "per_100_sessions": {k: round(v * 100 / sessions, 1) if sessions else None for k, v in counts.items()}}
    return found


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

    def nested(self, name, outer, inner):
        """{outer value: {inner value: sum}} over the counters of NAME that have both fields."""
        found = {}
        for c in self.counters:
            f = c["fields"]
            if c["name"] == name and outer in f and inner in f:
                row = found.setdefault(f[outer], {})
                row[f[inner]] = row.get(f[inner], 0) + c["value"]
        return found

    def histograms_by(self, name, field):
        """{field value: summed counts} over the histograms of NAME."""
        found = {}
        for h in self.histograms:
            if h["name"] == name and field in h["fields"]:
                key = h["fields"][field]
                found[key] = [a + b for a, b in zip(found[key], h["counts"])] if key in found else list(h["counts"])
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


# Live counters: what code inside the gateway counts as it happens (count, observe_value), and what the
# dashboard, the CLI and the MCP server report. They are merged into the rollup when it is built. When a UTC
# day closes, its counters are folded into its row once and removed here, so a closed row never changes. A
# count that arrives for a day already closed counts as telemetry.dropped{late}.

def count(name, value=1, now=None, **fields):
    """Add VALUE to the counter NAME with FIELDS for today. Checked against the telemetry catalog. It
    touches memory only and never raises: what the catalog refuses is counted as telemetry.dropped."""
    count_fields(name, fields, value, now)


def count_spooled(records, context=None):
    """Count RECORDS from a session's spool (counter_spool.take), at most MAX_SPOOLED. Anything else counts
    as dropped, and a count the catalog doesn't accept as the catalog says. CONTEXT ({role, family}) is
    what the gateway knows of the session and the code inside it doesn't."""
    if not isinstance(records, list):
        return
    for record in records[:MAX_SPOOLED]:
        if isinstance(record, dict) and isinstance(record.get("f"), dict):
            _count_record(record, context or {})
        else:
            _drop("bad_request")
    if len(records) > MAX_SPOOLED:
        _drop("cap", len(records) - MAX_SPOOLED)


def _count_record(record, context):
    """One spooled record: a histogram's value is a sample, any other event is a count."""
    event = telemetry_catalog.EVENTS.get(record.get("n"))
    fields = _spooled_fields(record.get("n"), record["f"], context)
    if record.get("n") == "agent.skill":
        _count_skill(fields, record.get("v", 1))
    elif event is not None and event.kind == "histogram":
        observe_value(record["n"], record.get("v"), **{str(k): v for k, v in fields.items()})
    else:
        count_fields(record.get("n"), fields, record.get("v", 1))


def _spooled_fields(name, fields, context):
    """FIELDS of a spooled record NAME, with the fields it declares but lacks taken from CONTEXT."""
    event = telemetry_catalog.EVENTS.get(name) if isinstance(name, str) else None
    if event is None:
        return fields
    return {**{k: v for k, v in context.items() if k in event.fields}, **fields}


def _count_skill(fields, value):
    """One spooled skill use, under the skill's local name. The catalog holds no private name, so it checks
    the other fields with the skill as other."""
    day = _day()
    try:
        clean = telemetry_catalog.validate("agent.skill", {**fields, "skill": telemetry_scrub.OTHER})
        clean["skill"] = telemetry_scrub.local_skill_name(fields.get("skill"))
        count = telemetry_catalog.EVENTS["agent.skill"].value.clean(value)
        _add_live(day, _skill_key(day, clean), "c", count)
    except Exception:
        _drop("bad_field", day=day)


def _skill_key(day, fields):
    """The counter key for FIELDS, under `other` when DAY already holds MAX_PRIVATE_SKILLS private ones."""
    key = ("agent.skill", tuple(sorted(fields.items())))
    if not _is_private_skill(key):
        return key
    with _live_lock:
        held = _live.get(day, {"c": {}})["c"]
        full = key not in held and sum(map(_is_private_skill, held)) >= MAX_PRIVATE_SKILLS
    return ("agent.skill", tuple(sorted({**fields, "skill": telemetry_scrub.OTHER}.items()))) if full else key


def _is_private_skill(key):
    name, fields = key
    if name != "agent.skill":
        return False
    skill = dict(fields)["skill"]
    return skill != telemetry_scrub.OTHER and telemetry_scrub.skill_name(skill) == telemetry_scrub.OTHER


def count_fields(name, fields, value=1, now=None):
    """count() with the fields as a dict, for fields that come from outside and may be named anything."""
    day = _day(now)
    try:
        event = telemetry_catalog.EVENTS.get(name) if isinstance(name, str) else None
        if event is None or event.kind != "counter":
            return _drop("unknown_event", day=day)
        clean = telemetry_catalog.validate(name, fields)
        _add_live(day, (name, tuple(sorted(clean.items()))), "c", event.value.clean(value))
    except Exception:
        _drop("bad_field", day=day)


def count_exception(source, exc, now=None):
    """Count EXC, caught in SOURCE, as `error.exception`: type and code location only. Never raises."""
    try:
        count_exception_fields(telemetry_scrub.exception_fields(source, exc), now)
    except Exception:
        _drop("bad_field")


def count_exception_fields(fields, now=None):
    """Count one `error.exception` with FIELDS unless the day already holds MAX_EXCEPTIONS distinct ones."""
    day = _day(now)
    try:
        key = ("error.exception", tuple(sorted(telemetry_catalog.validate("error.exception", fields).items())))
    except Exception:
        return _drop("bad_field", day=day)
    with _live_lock:
        held = _live.get(day, {"c": {}})["c"]
        full = key not in held and sum(name == "error.exception" for name, _ in held) >= MAX_EXCEPTIONS
    if full:
        return _drop("cap", day=day)
    _add_live(day, key, "c", 1)


CRASH_FILE = "crash"


def mark_crash():
    """Leave the crash marker: the gateway is exiting non-zero and can't flush. Holds no text. Never raises."""
    try:
        _write(os.path.join(_dir(), CRASH_FILE), "")
    except OSError:
        pass


def count_previous_crash():
    """On start: count `error.crash{source: server}` once if the last run left the marker, and remove it."""
    path = os.path.join(_dir(), CRASH_FILE)
    try:
        os.unlink(path)
    except OSError:
        return
    count("error.crash", source="server")


def observe_value(name, value, now=None, **fields):
    """Count VALUE in the bucket of the histogram NAME with FIELDS for today. Like count()."""
    day = _day(now)
    try:
        event = telemetry_catalog.EVENTS.get(name) if isinstance(name, str) else None
        if event is None or event.kind != "histogram":
            return _drop("unknown_event", day=day)
        clean = telemetry_catalog.validate(name, fields)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            return _drop("bad_field", day=day)
        _add_live(day, (name, tuple(sorted(clean.items()))), "h", (event.value.edges, value))
    except Exception:
        _drop("bad_field", day=day)


def _drop(reason, n=1, day=None):
    _add_live(day or _day(), ("telemetry.dropped", (("reason", reason),)), "c", n, capped=False)


def _add_live(day, key, kind, value, capped=True):
    global _live_dirty
    with _live_lock:
        entry = _live.setdefault(day, {"c": {}, "h": {}})
        if capped and key not in entry[kind] and len(entry["c"]) + len(entry["h"]) >= MAX_LIVE_KEYS:
            capped = None
        elif kind == "c":
            entry["c"][key] = entry["c"].get(key, 0) + value
        else:
            edges, sample = value
            found = entry["h"].setdefault(key, (edges, [0] * (len(edges) + 1)))[1]
            found[bisect.bisect_left(edges, sample)] += 1
        _live_dirty = True
    if capped is None:
        _drop("cap", day=day)


def _live_days_before(today):
    with _live_lock:
        return sorted(d for d in _live if d < today)


def _merge_live(rows):
    with _live_lock:
        for day, row in rows.items():
            entry = _live.get(day)
            for (name, fields), value in (entry["c"].items() if entry else ()):
                row.add(name, value, **dict(fields))
            for (name, fields), (edges, counts) in (entry["h"].items() if entry else ()):
                row.observe(name, edges, counts=counts, **dict(fields))


def _fold_live(days):
    """Forget the live counters of DAYS, now in their rows."""
    global _live_dirty
    with _live_lock:
        for day in days:
            _live_dirty |= _live.pop(day, None) is not None


def _drop_late(days, today):
    """Forget the live counters of DAYS, whose rows are closed already, and count each as late."""
    global _live_dirty
    with _live_lock:
        late = sum(len(e["c"]) + len(e["h"]) for e in (_live.pop(d, None) or {"c": {}, "h": {}} for d in days))
        _live_dirty = _live_dirty or bool(late)
    if late:
        _drop("late", late, today)


def load_live():
    """Read live.json into memory, adding to what is there. The gateway calls it once at start."""
    global _live_dirty
    found = _read_json(_live_path()).get("days")
    if not isinstance(found, dict):
        return
    for day, entry in found.items():
        try:
            for name, fields, value in entry.get("c", []):
                _add_live(day, (name, tuple(sorted(fields.items()))), "c", value)
            for name, fields, edges, counts in entry.get("h", []):
                with _live_lock:
                    key = (name, tuple(sorted(fields.items())))
                    mine = _live.setdefault(day, {"c": {}, "h": {}})["h"].setdefault(key, (tuple(edges), [0] * len(counts)))[1]
                    mine[:] = [a + b for a, b in zip(mine, counts)]
        except (AttributeError, TypeError, ValueError):
            continue
    with _live_lock:
        _live_dirty = False


def flush_live():
    """Write the live counters to live.json, when they changed. The gateway calls it every 5 minutes and at
    shutdown, on a worker thread."""
    global _live_dirty
    with _live_lock:
        if not _live_dirty:
            return
        days = {d: {"c": [[n, dict(f), v] for (n, f), v in e["c"].items()],
                    "h": [[n, dict(f), list(ed), list(c)] for (n, f), (ed, c) in e["h"].items()]}
                for d, e in _live.items()}
        _live_dirty = False
    try:
        _write(_live_path(), json.dumps({"v": V, "days": days}, sort_keys=True, separators=(",", ":")))
    except OSError:
        with _live_lock:
            _live_dirty = True
        raise


def reset_live():
    """Forget every live counter, for tests."""
    global _live_dirty
    with _live_lock:
        _live.clear()
        _live_dirty = False


def _live_path():
    return os.path.join(_dir(), LIVE_FILE)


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
    when locked, off while the install isn't paired with a collector (source `unpaired`), the stored Send
    choice, off. SOURCE names the winner so the UI can say who set it."""
    env = os.environ if env is None else env
    locked = settings_registry.telemetry_locked()
    if (env.get("DO_NOT_TRACK") or "").strip() == "1":
        return {"enabled": False, "source": "DO_NOT_TRACK", "locked": locked}
    found = settings_registry.resolve("telemetry.enabled", env)
    if found["source"] == "env":
        return {"enabled": found["value"], "source": found["env"], "locked": locked}
    if locked:  # the lock makes config.toml's value final, whatever local.toml says
        return {"enabled": _config_enabled(), "source": "config.toml", "locked": True}
    if not _paired():
        return {"enabled": False, "source": "unpaired", "locked": locked}
    stored = _read_json(_consent_path())
    if isinstance(stored, dict) and isinstance(stored.get("enabled"), bool):
        return {"enabled": stored["enabled"], "source": "consent.json", "locked": locked}
    return {"enabled": False, "source": "default", "locked": locked}


def _paired():
    from devbox.store import stats_pairing  # it imports this module
    return stats_pairing.paired()


def _config_enabled():
    return any(raw is True for raw, file in user_config.lookup("telemetry", "enabled") if file == "config.toml")


def set_consent(enabled, env=None):
    """Store the Send choice. Raises ValueError when DO_NOT_TRACK, DEVBOX_TELEMETRY or a lock decides, or
    to turn it on before the install is paired. Turning it off deletes the buffer, whoever turned it off."""
    current = telemetry_consent(env)
    if current["source"] == "unpaired" and enabled:
        raise ValueError("pair this install with a collector first: devbox telemetry pair URL --token-file FILE")
    if current["source"] not in ("consent.json", "default", "unpaired"):
        raise ValueError("telemetry is set by %s; change it where that is set" % current["source"])
    _write(_consent_path(), json.dumps({"enabled": bool(enabled), "decided_at": int(time.time())}))
    if not enabled:
        drop_buffer()
    return telemetry_consent(env)


def drop_buffer():
    """Delete <state>/stats/buffer*: what is queued to send. The pusher builds each body from daily.jsonl
    when it sends, so nothing queues and this usually finds nothing. The sent days in push.json stay: they
    say what the collector already has."""
    base = _dir()
    for name in os.listdir(base):
        if name.startswith("buffer"):
            try:
                os.unlink(os.path.join(base, name))
            except OSError:
                pass


def _consent_path():
    return os.path.join(_dir(), CONSENT_FILE)
