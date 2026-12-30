"""The telemetry catalog: every event and field a gateway may push to a telemetry collector, with its type.

A field that is not declared here can't be sent. The collector validates each pushed rollup row with
`validate_row`, and the pusher validates again before it sends. Every field is an enum, a bounded number,
a hash or a version: there is no free string type, so no name, path or text can ride along.

The values are written out here rather than imported from `stats` or `usage`, so a change to what may be
sent is a diff to this file. Tests tie each list to the code that writes it.

Versioning:
- Adding an event, an optional field or an enum value bumps that event's `v`.
- A collector rejects a whole day over an event it doesn't know, so update the collector before its senders.
- Removing or retyping a field bumps `SCHEMA`.
- The collector accepts `SCHEMA` and `SCHEMA - 1`.
- A sender below the collector's `min_schema` stops sending.

`python app/devbox/store/telemetry_catalog.py --json` writes telemetry-ingest/catalog.json, and `--markdown`
rewrites the event tables in docs/guide/telemetry.md. Standard library only, so both run without devbox on
the path. Not part of the remote helper bundle: only the gateway pushes.
"""
import argparse
import json
import math
import os
import re
import sys

SCHEMA = 1
ENUM_VALUE = re.compile(r"[a-z0-9_.-]{1,48}")
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
JSON_PATH = os.path.join(ROOT, "telemetry-ingest", "catalog.json")
DOC_PATH = os.path.join(ROOT, "docs", "guide", "telemetry.md")
DOC_START, DOC_END = "<!-- telemetry-catalog:start -->", "<!-- telemetry-catalog:end -->"
INLINE_VALUES = 8  # an enum with more values is listed below the table


class CatalogError(ValueError):
    """An event, field or value the catalog doesn't allow."""


# Types.

class Enum:
    def __init__(self, values, many=False):
        self.values = tuple(values)
        self.many = many
        bad = [v for v in self.values if not (isinstance(v, str) and ENUM_VALUE.fullmatch(v))]
        if bad or len(set(self.values)) != len(self.values):
            raise CatalogError("bad or repeated enum values: %r" % (bad or self.values,))

    def clean(self, value):
        if not self.many:
            return self._one(value)
        if not isinstance(value, list) or len(set(map(repr, value))) != len(value):
            raise CatalogError("expected a list of unique values")
        return [self._one(v) for v in value]

    def _one(self, value):
        if isinstance(value, str) and value in self.values:
            return value
        raise CatalogError("%r is not one of the allowed values" % (value,))

    def describe(self):
        return {"type": "enum", "values": list(self.values), **({"many": True} if self.many else {})}


class Int:
    def __init__(self, low, high):
        self.low, self.high = low, high

    def clean(self, value):
        if isinstance(value, bool) or not isinstance(value, int) or not self.low <= value <= self.high:
            raise CatalogError("%r is not an integer from %d to %d" % (value, self.low, self.high))
        return value

    def describe(self):
        return {"type": "int", "min": self.low, "max": self.high}


class Number:
    def __init__(self, low, high):
        self.low, self.high = low, high

    def clean(self, value):
        if not _finite(value) or not self.low <= value <= self.high:
            raise CatalogError("%r is not a number from %s to %s" % (value, self.low, self.high))
        return round(value, 6)

    def describe(self):
        return {"type": "number", "min": self.low, "max": self.high, "decimals": 6}


class Bucket:
    """A histogram's value: counts over fixed edges, never raw samples."""

    def __init__(self, edges):
        self.edges = tuple(edges)

    def clean(self, value):
        edges, counts = value
        if not isinstance(edges, list) or not all(_finite(e) for e in edges) or tuple(edges) != self.edges:
            raise CatalogError("edges %r are not the catalog's" % (edges,))
        if not (isinstance(counts, list) and len(counts) == len(self.edges) + 1 and all(_count(c) for c in counts)):
            raise CatalogError("counts must be %d non-negative integers" % (len(self.edges) + 1))
        return list(self.edges), list(counts)

    def describe(self):
        return {"type": "bucket", "edges": list(self.edges)}


class _Pattern:
    def __init__(self, name, pattern):
        self.name, self.pattern = name, re.compile(pattern)

    def clean(self, value):
        if isinstance(value, str) and self.pattern.fullmatch(value):
            return value
        raise CatalogError("%r is not a %s" % (value, self.name))

    def describe(self):
        return {"type": self.name, "pattern": self.pattern.pattern}


class _Bool:
    def clean(self, value):
        if isinstance(value, bool):
            return value
        raise CatalogError("%r is not true or false" % (value,))

    def describe(self):
        return {"type": "bool"}


Hash8 = _Pattern("hash8", r"[0-9a-f]{8}")
Version = _Pattern("version", r"\d+\.\d+\.\d+(-\w+)?")
Bool = _Bool()
TYPES = (Enum, Int, Number, Bucket, _Pattern, _Bool)  # the only types a field or value may have


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _count(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


class Field:
    def __init__(self, type_, optional=False):
        self.type, self.optional = type_, optional


class Event:
    def __init__(self, name, v, kind, purpose, fields, value):
        self.name, self.v, self.kind, self.purpose, self.fields, self.value = name, v, kind, purpose, fields, value

    def describe(self):
        return {"v": self.v, "kind": self.kind, "purpose": self.purpose, "value": self.value.describe(),
                "fields": {n: {**f.type.describe(), "optional": f.optional} for n, f in self.fields.items()}}


# Values.

ROLES = ("pm", "worker")
AGENTS = ("claude", "codex", "pi", "unknown")
ENV_TYPES = ("local", "ssh", "kubernetes", "other", "unknown")
FAMILIES = ("opus-5-6", "opus-5-5", "opus-5", "opus-4", "sonnet-5-6", "sonnet-5-5", "sonnet-5", "sonnet-4",
            "fable-5-2", "fable-5-1", "fable-5", "haiku-5-5", "haiku-4-5",
            "opus", "sonnet", "haiku", "fable", "mythos", "claude", "other")  # usage.FAMILIES, then other
EFFORTS = ("off", "minimal", "low", "medium", "high", "xhigh", "max", "default")  # spawn.EFFORTS of the agents, then default
PROVIDER_KINDS = ("openrouter", "claude_bridge", "anthropic", "openai", "other", "unknown")
TOKEN_KINDS = ("input", "output", "read", "write")
ERROR_EVENTS = ("stop_failure", "stuck", "stalled", "ci_gave_up")
API_ERRORS = ("rate_limit", "authentication_failed", "oauth_org_not_allowed", "account_on_hold", "billing_error",
              "invalid_request", "model_not_found", "server_error", "max_output_tokens", "cloud_credential_error",
              "unknown", "other")  # stats.API_ERRORS, then other
FAILED_TOOLS = ("bash", "powershell", "read", "write", "edit", "notebookedit", "glob", "grep", "webfetch", "websearch",
                "agent", "task", "skill", "toolsearch", "artifact", "askuserquestion", "exitplanmode", "monitor",
                "todowrite", "mcp_devbox", "mcp_other", "other")  # hook_signals.TOOLS
FAILURE_CAUSES = ("denied", "timeout", "exit_nonzero", "not_found", "invalid_input", "other")  # hook_signals.CAUSES
LIFETIME_EDGES = (300, 900, 1800, 3600, 7200, 14400, 28800, 86400, 172800, 604800)  # seconds
TICK_EDGES = (0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5)  # seconds
SPAWN_EDGES = (0.5, 1, 2, 5, 10, 30, 60, 120)  # seconds
TERMINAL_SWITCH_EDGES = TICK_EDGES  # seconds
SNAPSHOT_AGE_EDGES = (1, 2, 5, 10, 30, 60, 120)  # seconds
RECONNECT_SIDES = ("server", "tree_stream")
TURN_EDGES = (0, 1, 2, 5, 10, 20, 50, 100, 200)  # prompts or answers in one session
TURN_SECONDS_EDGES = (60, 300, 900, 1800, 3600, 7200, 14400, 28800, 86400)  # idle or waiting seconds in one session
MCP_SERVERS = ("devbox", "other")
BUNDLED_SKILLS = ("devbox-bao-elevate", "devbox-browser", "devbox-handoff", "devbox-journal", "devbox-msg", "devbox-needs",
                  "devbox-notes", "devbox-spawn", "devbox-todo", "devbox-work-manager")  # plugins/devbox/skills/
# The skills and workflows Claude Code ships with, sent by name.
CLAUDE_SKILLS = ("artifact-capabilities", "artifact-diagramming", "batch", "claude-api", "claude-approvals",
                 "claude-in-chrome", "code-review", "dataviz", "debug", "deep-research", "design", "design-sync",
                 "doctor", "eval-builder", "fewer-permission-prompts", "init", "keybindings-help", "loop", "motion",
                 "plugin-authoring", "review", "run", "run-skill-generator", "schedule", "security-review", "ship",
                 "simplify", "slides", "steward", "update-config", "verify", "whiteboard", "workflow-authoring")
# Skills from public plugins, sent by name. A plugin skill's `plugin:skill` is written `plugin.skill`.
PUBLIC_SKILLS = ("superpowers.brainstorming", "superpowers.diagnosing-superpowers", "superpowers.dispatching-parallel-agents",
                 "superpowers.executing-plans", "superpowers.finishing-a-development-branch",
                 "superpowers.receiving-code-review", "superpowers.requesting-code-review",
                 "superpowers.subagent-driven-development", "superpowers.systematic-debugging",
                 "superpowers.test-driven-development", "superpowers.using-git-worktrees", "superpowers.using-superpowers",
                 "superpowers.verification-before-completion", "superpowers.writing-plans", "superpowers.writing-skills",
                 "frontend-design.frontend-design")
# How a CLI or MCP call ended, from the gateway's response: refused is a 401 or 403.
RESULTS = ("ok", "error", "refused")
# The dashboard's features, counted once each by the page (app/web/ui/app/telemetry.js keeps the same list).
UI_FEATURES = ("pm_maximize", "pm_rail", "prompt_card", "widget_needs", "widget_todo", "widget_activity", "widget_notes",
               "widget_ports", "widget_files", "widget_work", "widget_git", "widget_settings", "widget_agents", "widget_usage", "other")
# `devbox` commands as the CLI names them in X-Devbox-Command: the command, plus its action where it has one.
CLI_COMMANDS = ("todo.add", "todo.start", "todo.done", "todo.block", "todo.complete", "todo.list", "needs.add",
                "needs.list", "needs.done", "needs.dismiss", "needs.merge", "board.show", "board.order", "board.dep",
                "journal.add", "journal.import", "journal.list", "handoff.write", "handoff.show", "widget.list",
                "widget.get", "widget.set", "widget.patch", "succeed", "session.set", "wait-ci", "watch.child",
                "watch.pr", "watch.run", "watch.list", "watch.cancel", "attention.dismiss", "attention.snooze", "attention.seen", "attention.unseen",
                "attention.workflow", "merge-ok", "doctor", "report", "stats",
                "telemetry.on", "telemetry.off", "telemetry.status", "update", "dotfiles.status", "env.list", "env.bootstrap", "forward", "spawn", "models",
                "kill", "adopt", "detach",
                "events", "prompts", "wait", "msg.send", "msg.config", "msg.inbox", "msg.ack", "msg.who",
                "notes.cat", "notes.append", "notes.write", "open", "other")
# The MCP server's tools (mcp_server._tools(), a test checks).
MCP_TOOLS = ("notes_read", "notes_append", "open_url", "msg_send", "msg_inbox", "session_spawn", "session_succeed",
             "session_kill", "session_wait", "session_set", "session_attention", "widget_get", "widget_patch",
             "needs_add", "needs_list", "needs_done", "todo_add", "todo_list", "todo_start", "todo_done", "todo_block",
             "todo_complete", "board_show", "board_order", "board_dep", "journal_add", "journal_list", "journal_import",
             "handoff_write", "handoff_show", "session_prompts", "session_prompt_answer", "ci_wait", "session_watch",
             "merge_ok",
             "provider_models", "other")
# Why a row or event was not counted or sent: the local counters' own reasons, the scrubber's, then the pusher's.
DROP_REASONS = ("cap", "unknown_event", "bad_field", "late", "bad_request", "secret", "long_run", "email", "url", "ip",
                "path", "hostname", "identity", "push_rejected", "push_invalid", "too_old")
EXCEPTIONS = ("arithmeticerror", "assertionerror", "attributeerror", "baseexception", "baseexceptiongroup",
              "blockingioerror", "brokenpipeerror", "buffererror", "childprocesserror", "connectionabortederror",
              "connectionerror", "connectionrefusederror", "connectionreseterror", "eoferror", "exception",
              "exceptiongroup", "fileexistserror", "filenotfounderror", "floatingpointerror", "generatorexit",
              "importerror", "indentationerror", "indexerror", "interruptederror", "isadirectoryerror",
              "keyboardinterrupt", "keyerror", "lookuperror", "memoryerror", "modulenotfounderror", "nameerror",
              "notadirectoryerror", "notimplementederror", "oserror", "overflowerror", "permissionerror",
              "processlookuperror", "recursionerror", "referenceerror", "runtimeerror", "stopasynciteration",
              "stopiteration", "syntaxerror", "systemerror", "systemexit", "taberror", "timeouterror", "typeerror",
              "unboundlocalerror", "unicodedecodeerror", "unicodeencodeerror", "unicodeerror",
              "unicodetranslateerror", "valueerror", "zerodivisionerror")  # built-in exception class names, lowercased

COUNT = Int(0, 10**9)
role = Field(Enum(ROLES))
family = Field(Enum(FAMILIES))


def _counter(name, purpose, value=COUNT, v=1, **fields):
    return Event(name, v, "counter", purpose, fields, value)


def _histogram(name, purpose, edges, v=1, **fields):
    return Event(name, v, "histogram", purpose, fields, Bucket(edges))


EVENTS = {e.name: e for e in (
    _counter("agent.session", "Sessions that ended, by role, agent, env type, model family, effort and provider kind.", v=4,
             role=role, agent=Field(Enum(AGENTS)), env_type=Field(Enum(ENV_TYPES)),
             family=Field(Enum(FAMILIES), optional=True), effort=Field(Enum(EFFORTS), optional=True),
             provider=Field(Enum(PROVIDER_KINDS), optional=True)),
    _counter("agent.tokens", "Tokens spent, by model family, role, provider kind and token kind.", Number(0, 10**12), v=3,
             family=family, role=role, kind=Field(Enum(TOKEN_KINDS)),
             provider=Field(Enum(PROVIDER_KINDS), optional=True)),
    _counter("agent.cost_usd", "Estimated cost in US dollars, by model family, role and provider kind.", Number(0, 10**6), v=3,
             family=family, role=role, provider=Field(Enum(PROVIDER_KINDS), optional=True)),
    _counter("pr.merged", "Pull requests merged, by the role of the session that opened them.", role=role),
    _counter("agent.skill", "Skill uses: a bundled, built-in or public skill by name, any other skill as other.", v=3,
             skill=Field(Enum(BUNDLED_SKILLS + CLAUDE_SKILLS + PUBLIC_SKILLS + ("other",))), family=family, role=role),
    _counter("agent.mcp", "MCP tool calls, by server: devbox's own, any other as other.",
             server=Field(Enum(MCP_SERVERS)), role=role),
    _counter("agent.compact", "Context compactions.", role=role),
    _counter("agent.context_high", "Times a session's context ran high."),
    _counter("agent.tool_failures", "Tool calls that failed.", role=role),
    _counter("agent.subagents", "Subagents that finished.", role=role),
    _counter("agent.subagent_seconds", "Seconds subagents ran.", Number(0, 10**8), role=role),
    _counter("error.event", "Reliability events, by kind.", kind=Field(Enum(ERROR_EVENTS))),
    _counter("error.stop_failure", "Turns that stopped on an API error, by error type.", error=Field(Enum(API_ERRORS))),
    _counter("error.tool_failure", "Tool calls that failed, by tool and cause.", tool=Field(Enum(FAILED_TOOLS)),
             cause=Field(Enum(FAILURE_CAUSES))),
    _counter("error.tool_refusal", "Tool calls auto mode refused, by tool.", tool=Field(Enum(FAILED_TOOLS))),
    _counter("error.user_action", "Dashboard actions that failed or were refused.", result=Field(Enum(("failed", "refused")))),
    _counter("telemetry.dropped", "Events or rows that were not counted or sent, by reason.", v=2,
             reason=Field(Enum(DROP_REASONS))),
    _counter("ui.feature", "Dashboard features used, counted by the page.", feature=Field(Enum(UI_FEATURES)), v=4),
    _counter("cli.command", "devbox CLI commands that reached the gateway, by command and result.", v=2,
             command=Field(Enum(CLI_COMMANDS)), result=Field(Enum(RESULTS))),
    _counter("mcp.tool", "MCP tool calls that reached the gateway, by tool and result.", v=2,
             tool=Field(Enum(MCP_TOOLS)), result=Field(Enum(RESULTS))),
    _counter("error.status_tick", "Status-hub ticks that failed."),
    _counter("error.exception", "Uncaught exceptions, by source, built-in type and code location.", v=2,
             source=Field(Enum(("gateway", "hub", "helper", "hook", "web"))),
             exc_type=Field(Enum(EXCEPTIONS + ("other",))), frame=Field(Hash8)),
    _counter("error.crash", "Gateway starts that followed a crash of the previous run.",
             source=Field(Enum(("server",)))),
    _histogram("agent.lifetime_seconds", "How long sessions lived, from start to end.", LIFETIME_EDGES, role=role),
    _histogram("agent.prompts", "Prompts the user sent, per ended session.", TURN_EDGES, role=role),
    _histogram("agent.answers", "Answers the agent finished, per ended session.", TURN_EDGES, role=role),
    _histogram("agent.idle_seconds", "Seconds finished answers waited for the next prompt, per ended session.",
               TURN_SECONDS_EDGES, role=role),
    _histogram("agent.waiting_seconds", "Seconds permission requests waited for the user, per ended session.",
               TURN_SECONDS_EDGES, role=role),
    _histogram("perf.status_tick_seconds", "How long status-hub ticks took.", TICK_EDGES),
    _histogram("perf.spawn_seconds", "From a spawn request to the agent's first SessionStart.", SPAWN_EDGES,
               env_type=Field(Enum(ENV_TYPES)), agent=Field(Enum(AGENTS))),
    _histogram("perf.terminal_switch_seconds", "From a click on a session to its terminal loading.",
               TERMINAL_SWITCH_EDGES, env_type=Field(Enum(ENV_TYPES))),
    _histogram("perf.remote_snapshot_age_seconds", "Age of the remote helper snapshot at each status tick.",
               SNAPSHOT_AGE_EDGES, env_type=Field(Enum(ENV_TYPES))),
    _counter("perf.ws_reconnect", "Terminal relays that ended without a client close, and tree stream reconnects.",
             env_type=Field(Enum(ENV_TYPES)), side=Field(Enum(RECONNECT_SIDES))),
)}

# The envelope's `install`, sent once per push.
INSTALL = {"devbox_version": Field(Version), "deploy": Field(Enum(("docker", "kubernetes", "native"))),
           "platform": Field(Enum(("linux", "darwin"))), "arch": Field(Enum(("x86_64", "arm64"))),
           "env_types": Field(Enum(("local", "ssh", "kubernetes"), many=True))}


# Validation.

def validate(name, fields):
    """FIELDS of event NAME, cleaned; raises CatalogError for an unknown event or field, a missing required
    field, or a value of the wrong type or out of range."""
    event = EVENTS.get(name) if isinstance(name, str) else None
    if event is None:
        raise CatalogError("unknown event %r" % (name,))
    return _cleaned(event.fields, fields, name)


def _cleaned(declared, fields, what):
    if not isinstance(fields, dict):
        raise CatalogError("%s: fields must be an object" % what)
    unknown = sorted(set(fields) - set(declared), key=str)
    missing = sorted(n for n, f in declared.items() if not f.optional and n not in fields)
    if unknown or missing:
        raise CatalogError("%s: unknown fields %r, missing fields %r" % (what, unknown, missing))
    try:
        return {n: declared[n].type.clean(v) for n, v in fields.items()}
    except CatalogError as e:
        raise CatalogError("%s: %s" % (what, e)) from None


def validate_row(row):
    """A rollup row as devbox/store/stats.py writes it, cleaned; raises CatalogError if any part of it is not
    allowed. The day's range, the caps and rate limits are the collector's to check."""
    if not isinstance(row, dict) or set(row) != {"day", "v", "closed", "counters", "histograms"}:
        raise CatalogError("a row has exactly day, v, closed, counters and histograms")
    if not (isinstance(row["day"], str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", row["day"])):
        raise CatalogError("day must be YYYY-MM-DD")
    if not (isinstance(row["counters"], list) and isinstance(row["histograms"], list)):
        raise CatalogError("counters and histograms must be lists")
    return {"day": row["day"], "v": Int(1, 10**6).clean(row["v"]), "closed": Bool.clean(row["closed"]),
            "counters": [_counter_item(c) for c in row["counters"]],
            "histograms": [_histogram_item(h) for h in row["histograms"]]}


def _counter_item(item):
    event = _event_of(item, ("name", "fields", "value"), "counter")
    return {"name": event.name, "fields": validate(event.name, item["fields"]), "value": event.value.clean(item["value"])}


def _histogram_item(item):
    event = _event_of(item, ("name", "fields", "edges", "counts"), "histogram")
    edges, counts = event.value.clean((item["edges"], item["counts"]))
    return {"name": event.name, "fields": validate(event.name, item["fields"]), "edges": edges, "counts": counts}


def _event_of(item, keys, kind):
    if not isinstance(item, dict) or set(item) != set(keys):
        raise CatalogError("a %s has exactly %s" % (kind, ", ".join(keys)))
    event = EVENTS.get(item["name"]) if isinstance(item["name"], str) else None
    if event is None or event.kind != kind:
        raise CatalogError("%r is not a %s event" % (item["name"], kind))
    return event


def validate_install(install):
    """The push envelope's `install`, cleaned; raises CatalogError like validate."""
    return _cleaned(INSTALL, install, "install")


def accepts(schema):
    """Whether a collector at this SCHEMA accepts a push of SCHEMA."""
    return isinstance(schema, int) and not isinstance(schema, bool) and schema in (SCHEMA, SCHEMA - 1)


# Rendering.

def catalog_json():
    """The catalog as JSON, for a validator outside devbox."""
    found = {"schema": SCHEMA, "events": {n: e.describe() for n, e in sorted(EVENTS.items())},
             "install": {n: {**f.type.describe(), "optional": f.optional} for n, f in INSTALL.items()}}
    return json.dumps(found, indent=2, sort_keys=True) + "\n"


def markdown_tables():
    """The event table and the long value lists for docs/guide/telemetry.md, between the markers."""
    lines = ["Schema version: %d." % SCHEMA, "", "| Event | v | Kind | Value | Fields | Purpose |", "|---|---|---|---|---|---|"]
    long_lists = {}
    for name, event in sorted(EVENTS.items()):
        fields = [_field_markdown(n, f, long_lists) for n, f in event.fields.items()]
        lines.append("| `%s` | %d | %s | %s | %s | %s |" % (name, event.v, event.kind, _type_markdown(event.value, long_lists, name),
                                                          "<br>".join(fields) or "none", event.purpose))
    lines += ["", "Install, sent once per push: " + "; ".join(_field_markdown(n, f, long_lists) for n, f in INSTALL.items()) + "."]
    for label, values in sorted(long_lists.items()):
        lines += ["", "`%s`: %s." % (label, ", ".join("`%s`" % v for v in values))]
    return "\n".join([DOC_START, ""] + lines + ["", DOC_END])


def _field_markdown(name, field, long_lists):
    return "`%s`%s: %s" % (name, " (optional)" if field.optional else "", _type_markdown(field.type, long_lists, name))


def _type_markdown(type_, long_lists, label):
    info = type_.describe()
    if info["type"] == "enum":
        if len(type_.values) > INLINE_VALUES:
            long_lists[label] = type_.values
            return "one of %d values, listed below" % len(type_.values)
        return ("list of " if type_.many else "") + ", ".join(type_.values)
    if info["type"] in ("int", "number"):
        return "%s from %s to %s" % (info["type"], info["min"], info["max"])
    if info["type"] == "bucket":
        return "counts over edges " + ", ".join(str(e) for e in info["edges"])
    return info["type"]


def replace_doc_section(text):
    """TEXT with the part between the markers replaced by markdown_tables()."""
    start, end = text.index(DOC_START), text.index(DOC_END) + len(DOC_END)
    return text[:start] + markdown_tables() + text[end:]


def main(argv=None):
    args = _parser().parse_args(argv)
    if args.json:
        _write(JSON_PATH, catalog_json())
    if args.markdown:
        with open(DOC_PATH) as f:
            _write(DOC_PATH, replace_doc_section(f.read()))
    return 0


def _parser():
    parser = argparse.ArgumentParser(description="Write the telemetry catalog's generated files.")
    parser.add_argument("--json", action="store_true", help="write telemetry-ingest/catalog.json")
    parser.add_argument("--markdown", action="store_true", help="rewrite the event tables in docs/guide/telemetry.md")
    return parser


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


if __name__ == "__main__":
    sys.exit(main())
