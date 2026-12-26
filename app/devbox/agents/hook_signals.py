"""Progress and graph signals from hook payloads, for the pane's `<pane>.signals.json`.

Pure: `update` takes the pane's current signals and one payload and returns the new signals, and
`devbox_store.record_hook_signal` reads and writes the file under the session lock. Ships in the
remote helper bundle, so it runs on Python 3.10 and imports only bundled modules.

Signals are summaries, never payloads. Every string kept goes through `redact` and is cut to
TEXT_MAX bytes; lists are capped, so the file stays small however long the session runs:

    session_id   the agent conversation these belong to; a new one starts from nothing
    subagents    {active: [{id, type, started}], done, seconds}   SubagentStart/Stop
    compact      {at, trigger, count}                             PreCompact
    failures     {count, last: {at, tool, error},                 PostToolUseFailure
                  by: {"tool/cause": count}}, from TOOLS and CAUSES
    refusals     {count, by: {tool: count}}, from TOOLS           PermissionDenied (auto mode refused the call)
    checkpoints  [{at, kind: commit|pr|issue|artifact, text}], newest last
                                                                  PostToolUse of `git commit`, `gh pr create`,
                                                                  `gh issue create|edit` and an Artifact publish
    todos        {done, total}                                    PostToolUse of Claude's TodoWrite, Codex's update_plan
    summary      {at, text}: the first line of the agent's last message                 Stop
    stop_failure {at, error}: the turn ended on an API error; cleared by the next Stop  StopFailure
    turns        {prompts, answers, idle_seconds, waiting_seconds, stopped_at, asked_at}
                                                                  UserPromptSubmit, Stop, PermissionRequest and
                                                                  the PostToolUse(Failure) that answers it
"""
import calendar
import json
import re
import subprocess
import time

from devbox import redact

TEXT_MAX = 200
MAX_SUBAGENTS = 16
MAX_CHECKPOINTS = 8
FRESH_SECONDS = 120
MAX_GAP = 86400  # one idle or waiting stretch counts for at most a day: a session left overnight isn't a day's work
PROBE_TIMEOUT = 3
VERSION_HEAD = 65536
_VERSION = re.compile(r"[0-9][0-9A-Za-z.+-]{0,31}")
_GIT_COMMIT = re.compile(r"(?:^|[\s;&|(])git(?:\s+-[Cc]\s+\S+)*\s+commit\b")
_GH_PR_CREATE = re.compile(r"(?:^|[\s;&|(])gh\s+pr\s+create\b")
_COMMIT_LINE = re.compile(r"^\[[^\]\s]+(?: \([^)]*\))? ([0-9a-f]{7,40})\] (.+)$", re.MULTILINE)
_PR_URL = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+")
_GH_ISSUE_WRITE = re.compile(r"(?:^|[\s;&|(])gh\s+issue\s+(?:create|edit)\b")
_ISSUE_URL = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/issues/\d+")
_ARTIFACT_URL = re.compile(r"https://claude\.ai/(?:code/)?artifact/[\w-]+")

DEVBOX_MCP_SERVERS = ("devbox", "plugin_devbox_devbox")
# What a failed tool call is counted under: built-in tools by their lowercased name, MCP tools as devbox's or
# another server's, everything else as other. A custom tool's name is never kept.
BUILTIN_TOOLS = ("bash", "powershell", "read", "write", "edit", "notebookedit", "glob", "grep", "webfetch", "websearch",
                 "agent", "task", "skill", "toolsearch", "artifact", "askuserquestion", "exitplanmode", "monitor",
                 "todowrite")
TOOLS = BUILTIN_TOOLS + ("mcp_devbox", "mcp_other", "other")
CAUSES = ("denied", "timeout", "exit_nonzero", "not_found", "invalid_input", "other")
SHELL_TOOLS = ("bash", "powershell")
_EXIT_CODE = re.compile(r"Exit code [1-9]\d*")
_SHELL_TIMEOUT = re.compile(r"^Command timed out after ", re.MULTILINE)
# Matched at the start of the first line only: text further in may be quoted from a file or a server.
_CAUSE_PATTERNS = tuple((cause, re.compile(pattern)) for cause, pattern in (
    ("denied", r"Permission (to use .+ has been|for this (action|command) was) denied|The user doesn't want to proceed"
               r"|EACCES\b|EPERM\b|Request failed with status code (401|403)\b"),
    ("timeout", r"MCP error -32001\b|ETIMEDOUT\b|Request timed out|timeout of \d+ ?ms exceeded|Command timed out after "),
    ("not_found", r"File does not exist|File not found|ENOENT\b|(Error: )?No such tool"
                  r"|String to replace not found|Request failed with status code 404\b"),
    ("invalid_input", r"InputValidationError|Input validation error|MCP error -32602\b"),
))


def update(signals, payload, now):
    """SIGNALS after one hook event, or None when the event says nothing about them."""
    event = payload.get("hook_event_name")
    handler, timer = _HANDLERS.get(event), _TURN_HANDLERS.get(event)
    if handler is None and timer is None:
        return None
    session_id = _owner_session(signals, payload)
    current = signals if signals.get("session_id") == session_id else {"session_id": session_id}
    changed = handler(dict(current), payload, now) if handler else None
    if timer:
        changed = timer(dict(changed or current), payload, now) or changed
    if changed is None:
        return None if current is signals else current
    return changed


def _owner_session(signals, payload):
    """The conversation PAYLOAD belongs to. A subagent's own tool events carry its `agent_id` and belong to
    the session running it, whatever thread id the harness stamps on them."""
    inside_subagent = payload.get("agent_id") and payload.get("hook_event_name") not in ("SubagentStart", "SubagentStop")
    if inside_subagent and signals.get("session_id"):
        return signals["session_id"]
    return _text(payload.get("session_id"))


def harness_version(agent, transcript_path):
    """The agent's version from the head of its transcript, or "" when it doesn't say (yet).

    Neither harness puts it in hook payloads. Claude writes `version` on each transcript line;
    Codex writes `cli_version` in the rollout's first line (`session_meta`)."""
    for line in _head(transcript_path).splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        version = _record_version(agent, record) if isinstance(record, dict) else None
        if isinstance(version, str) and _VERSION.fullmatch(version):
            return version
    return ""


def _record_version(agent, record):
    if agent == "claude":
        return record.get("version")
    meta = record.get("payload") if record.get("type") == "session_meta" else None
    return meta.get("cli_version") if isinstance(meta, dict) else None


def _head(path):
    if not isinstance(path, str) or not path:
        return ""
    try:
        with open(path, "rb") as f:
            return f.read(VERSION_HEAD).decode(errors="ignore")
    except OSError:
        return ""


def _session_start(signals, payload, now):
    return signals


def _subagent_start(signals, payload, now):
    subagents = _subagents(signals)
    started = {"id": _line(payload.get("agent_id")), "type": _line(payload.get("agent_type")), "started": now}
    subagents["active"] = (subagents["active"] + [started])[-MAX_SUBAGENTS:]
    signals["subagents"] = subagents
    return signals


def _subagent_stop(signals, payload, now):
    """Claude 2.1.358 fires a SubagentStop for its prompt suggestion with no SubagentStart. A stop for an id
    that isn't active counts for nothing (so does one whose start MAX_SUBAGENTS already trimmed)."""
    subagents = _subagents(signals)
    agent_id = _line(payload.get("agent_id"))
    ended = [a for a in subagents["active"] if a.get("id") == agent_id]
    if not ended:
        return None
    subagents["active"] = [a for a in subagents["active"] if a.get("id") != agent_id]
    subagents["done"] += 1
    subagents["seconds"] = round(subagents["seconds"] + max(0, now - ended[0]["started"]), 1)
    signals["subagents"] = subagents
    return signals


def _subagents(signals):
    """A fresh copy of the subagents record, so a caller's dict is never changed in place."""
    old = signals.get("subagents") or {}
    return {"active": list(old.get("active") or []), "done": old.get("done", 0), "seconds": old.get("seconds", 0)}


def _pre_compact(signals, payload, now):
    count = (signals.get("compact") or {}).get("count", 0) + 1
    signals["compact"] = {"at": now, "trigger": _line(payload.get("trigger")), "count": count}
    return signals


def _tool_failure(signals, payload, now):
    """A failed tool call; the user interrupting one isn't a failure."""
    if payload.get("is_interrupt") is True:
        return None
    old = signals.get("failures") or {}
    last = {"at": now, "tool": _line(payload.get("tool_name")), "error": _line(payload.get("error"))}
    signals["failures"] = {"count": old.get("count", 0) + 1, "last": last, "by": _counted_by(old, payload)}
    return signals


def _counted_by(failures, payload):
    """A fresh copy of FAILURES' counts per tool and cause, with PAYLOAD's added."""
    by = dict(failures.get("by") or {})
    tool = tool_group(payload.get("tool_name"))
    key = failure_key(tool, failure_cause(tool, payload.get("error")))
    by[key] = by.get(key, 0) + 1
    return by


def _permission_denied(signals, payload, now):
    """A call auto mode refused. It never ran, so it is no failure; only its tool is kept, never the
    call or the reason."""
    old = signals.get("refusals") or {}
    by = dict(old.get("by") or {})
    tool = tool_group(payload.get("tool_name"))
    by[tool] = by.get(tool, 0) + 1
    signals["refusals"] = {"count": old.get("count", 0) + 1, "by": by}
    return signals


def failure_key(tool, cause):
    """"tool/cause", each from its fixed list, else other: what a helper sends is held to the lists too."""
    return (tool if tool in TOOLS else "other") + "/" + (cause if cause in CAUSES else "other")


def tool_group(name):
    """The TOOLS entry a tool NAME is counted under."""
    if not isinstance(name, str):
        return "other"
    if name.startswith("mcp__"):
        return "mcp_devbox" if name.split("__")[1] in DEVBOX_MCP_SERVERS else "mcp_other"
    return name.lower() if name.lower() in BUILTIN_TOOLS else "other"


def failure_cause(tool, error):
    """The CAUSES entry for TOOL's hook ERROR text, other unless it is certain. A shell's output follows its
    exit code, so only the harness's own timeout line is looked for in it."""
    text = _text(error).strip()
    if tool in SHELL_TOOLS and _EXIT_CODE.match(text):
        return "timeout" if _SHELL_TIMEOUT.search(text) else "exit_nonzero"
    text = text.removeprefix("<tool_use_error>")
    return next((cause for cause, pattern in _CAUSE_PATTERNS if pattern.match(text)), "other")


def _tool_done(signals, payload, now):
    if payload.get("tool_name") == "TodoWrite":
        return _todos(signals, payload.get("tool_input"))
    if payload.get("tool_name") == "update_plan":
        return _plan(signals, payload)
    if payload.get("tool_name") == "Artifact":
        checkpoint = _artifact(payload.get("tool_input"), payload.get("tool_response"))
    else:
        checkpoint = _checkpoint(payload.get("tool_input"), payload.get("tool_response"), payload.get("cwd"), now,
                                 signals.get("checkpoints") or [])
    if checkpoint is None:
        return None
    signals["checkpoints"] = ((signals.get("checkpoints") or []) + [{"at": now, **checkpoint}])[-MAX_CHECKPOINTS:]
    return signals


def _todos(signals, tool_input):
    """Counts only: the items themselves go to the todo widget (todo.mirror_claude)."""
    return _step_counts(signals, tool_input.get("todos") if isinstance(tool_input, dict) else None)


def _plan(signals, payload):
    """Counts from Codex's update_plan, `{explanation, plan: [{step, status}]}`. A subagent's own plan
    (its tool events carry `agent_id`) is not the session's."""
    if payload.get("agent_id"):
        return None
    tool_input = payload.get("tool_input")
    return _step_counts(signals, tool_input.get("plan") if isinstance(tool_input, dict) else None)


def _step_counts(signals, steps):
    if not isinstance(steps, list):
        return None
    done = sum(1 for t in steps if isinstance(t, dict) and t.get("status") == "completed")
    signals["todos"] = {"done": done, "total": len(steps)}
    return signals


def _checkpoint(tool_input, response, cwd=None, now=0.0, known=()):
    """{kind, text} for a shell call that made a commit or opened a PR, judged by what it printed.

    The command only says what was tried; the output says it worked: `[branch abc1234] subject`
    from git, the new PR's URL from gh. When the output was cut (`| tail`) or silent (`git commit -q`),
    the repo in CWD says instead."""
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str):
        return None
    output = _output(response)
    commit = _COMMIT_LINE.search(output) if _GIT_COMMIT.search(command) else None
    if commit:
        return {"kind": "commit", "text": _line(commit[1][:12] + " " + commit[2])}
    url = _PR_URL.search(output) if _GH_PR_CREATE.search(command) else None
    if url:
        return {"kind": "pr", "text": _line(url[0])}
    quiet = _repo_checkpoint(command, output, cwd, now)
    if quiet and not _already_recorded(quiet, known):
        return quiet
    url = _ISSUE_URL.search(output) if _GH_ISSUE_WRITE.search(command) else None
    if url:
        return {"kind": "issue", "text": _line(url[0])}
    return None


def _repo_checkpoint(command, output, cwd, now):
    """The commit or PR a command made whose output did not show it, read from the repo; None when the
    repo shows nothing made in the last FRESH_SECONDS."""
    if _GIT_COMMIT.search(command) and not _nothing_made(output):
        return _head_commit(cwd, now)
    if _GH_PR_CREATE.search(command):
        return _branch_pr(cwd, now)
    return None


def _already_recorded(checkpoint, known):
    """A repo read finds the newest commit or PR again after a call that made none (a failed
    `git commit | tail`), so it only counts when it is not already a checkpoint."""
    return any(c.get("kind") == checkpoint["kind"] and c.get("text") == checkpoint["text"] for c in known)


def _nothing_made(output):
    """git's own report that the commit made nothing."""
    return "nothing to commit" in output or "no changes added" in output


def _head_commit(cwd, now):
    out = _probe(["git", "log", "-1", "--format=%ct %h %s"], cwd)
    fields = (out or "").strip().split(" ", 2)
    if len(fields) < 3 or not fields[0].isdigit() or now - int(fields[0]) > FRESH_SECONDS:
        return None
    return {"kind": "commit", "text": _line(fields[1] + " " + fields[2])}


def _branch_pr(cwd, now):
    out = _probe(["gh", "pr", "view", "--json", "url,createdAt"], cwd)
    try:
        pr = json.loads(out or "")
        created = _epoch(pr["createdAt"])
        url = _PR_URL.fullmatch(pr["url"])
    except (ValueError, KeyError, TypeError):
        return None
    if url is None or now - created > FRESH_SECONDS:
        return None
    return {"kind": "pr", "text": _line(url[0])}


def _epoch(stamp):
    """Seconds since the epoch of gh's `2026-12-25T10:00:00Z`."""
    return calendar.timegm(time.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ"))


def _probe(argv, cwd):
    """Stdout of a quick read-only command, or None when it fails or hangs."""
    try:
        done = subprocess.run(argv, cwd=cwd if isinstance(cwd, str) else None, capture_output=True,
                              text=True, timeout=PROBE_TIMEOUT, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def _artifact(tool_input, response):
    """{kind: artifact} for an Artifact call that published a page (a spike's design). Its URL is a private
    link, so it is not kept."""
    action = tool_input.get("action", "publish") if isinstance(tool_input, dict) else None
    if action != "publish" or (isinstance(tool_input, dict) and tool_input.get("asset")):
        return None
    text = response if isinstance(response, str) else json.dumps(response) if response is not None else ""
    url = _ARTIFACT_URL.search(text)
    return {"kind": "artifact", "text": "published"} if url else None


def _output(response):
    """Shell output: Claude's Bash sends {stdout, stderr}, Codex {output}."""
    if isinstance(response, str):
        return response
    if not isinstance(response, dict):
        return ""
    return "\n".join(v for v in (response.get("stdout"), response.get("output")) if isinstance(v, str))


def _stop(signals, payload, now):
    signals.pop("stop_failure", None)
    text = _line(payload.get("last_assistant_message"))
    if text:
        signals["summary"] = {"at": now, "text": text}
    return signals


def _stop_failure(signals, payload, now):
    signals["stop_failure"] = {"at": now, "error": _line(payload.get("error"))}
    return signals


# Turns: how often the user prompted and the agent answered, how long a finished answer waited for the next
# prompt (idle), and how long a permission request waited for the user (waiting).

def _turns(signals):
    """A fresh copy of the turns record."""
    old = signals.get("turns") or {}
    return {"prompts": old.get("prompts", 0), "answers": old.get("answers", 0), "idle_seconds": old.get("idle_seconds", 0),
            "waiting_seconds": old.get("waiting_seconds", 0), "stopped_at": old.get("stopped_at"), "asked_at": old.get("asked_at")}


def _gap(since, now):
    return round(min(max(0, now - since), MAX_GAP), 1) if isinstance(since, (int, float)) else 0


def _answered(turns, now):
    """TURNS with a pending permission request, if any, counted as waited on until NOW."""
    turns["waiting_seconds"] = round(turns["waiting_seconds"] + _gap(turns["asked_at"], now), 1)
    turns["asked_at"] = None
    return turns


def _turn_prompt(signals, payload, now):
    turns = _answered(_turns(signals), now)
    turns["prompts"] += 1
    turns["idle_seconds"] = round(turns["idle_seconds"] + _gap(turns["stopped_at"], now), 1)
    turns["stopped_at"] = None
    signals["turns"] = turns
    return signals


def _turn_stop(signals, payload, now):
    """A finished answer. A Stop after a stop hook blocked the last one is the same answer going on."""
    turns = _answered(_turns(signals), now)
    if not payload.get("stop_hook_active"):
        turns["answers"] += 1
    turns["stopped_at"] = now
    signals["turns"] = turns
    return signals


def _turn_asked(signals, payload, now):
    turns = _turns(signals)
    if turns["asked_at"] is not None:
        return None
    turns["asked_at"] = now
    signals["turns"] = turns
    return signals


def _turn_tool_done(signals, payload, now):
    """The tool a permission request was for ran (or failed): the user answered."""
    turns = _turns(signals)
    if turns["asked_at"] is None:
        return None
    signals["turns"] = _answered(turns, now)
    return signals


def _line(value):
    """The first non-blank line of VALUE, scrubbed and cut to TEXT_MAX bytes; "" for a non-string."""
    if not isinstance(value, str):
        return ""
    first = next((line.strip() for line in value.splitlines() if line.strip()), "")
    raw = redact.redact(first, mask_urls=True).encode()
    return raw.decode() if len(raw) <= TEXT_MAX else raw[:TEXT_MAX].decode(errors="ignore") + "…"


def _text(value):
    return value if isinstance(value, str) else ""


_HANDLERS = {
    "SessionStart": _session_start,
    "SubagentStart": _subagent_start,
    "SubagentStop": _subagent_stop,
    "PreCompact": _pre_compact,
    "PostToolUseFailure": _tool_failure,
    "PermissionDenied": _permission_denied,
    "PostToolUse": _tool_done,
    "Stop": _stop,
    "StopFailure": _stop_failure,
}
_TURN_HANDLERS = {
    "UserPromptSubmit": _turn_prompt,
    "Stop": _turn_stop,
    "PermissionRequest": _turn_asked,
    "PostToolUse": _turn_tool_done,
    "PostToolUseFailure": _turn_tool_done,
}
