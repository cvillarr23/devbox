"""What the agents in a session are doing: sessions/<name>/agents/ and the spawn, pane and resume records.

Hooks write it, the gateway and the remote helper read it. Paths, locks and atomic writes come from the store.
"""
import contextlib
import hashlib
import json
import os
import re
import time
import traceback

from devbox.agents import agent_process
from devbox.agents import codex_daemon
from devbox.agents import harnesses
from devbox.agents import lifecycle
from devbox import hook_signals
from devbox.agents import proc_info
from devbox.agents import prompt_templates
from devbox.store import devbox_store as store
from devbox.store import pane_layouts


# --- agent status: sessions/<name>/agents/<pane>.json ----------------------
# Written by devbox-status from Claude Code / Codex hooks (one file per zellij
# pane), read by the dashboard for the favicon/title/notifications.

AGENTS = harnesses.AGENTS
# What spawn.json and resume.json record of a provider session: references and URLs, never a key.
PROVIDER_KEYS = ("provider", "base_url", "key_ref", "small_model")
PANE_RE = re.compile(r"^[0-9]{1,6}$")
# Most urgent first; an acked "done" counts as idle.
STATE_PRIORITY = {"waiting": 4, "working": 3, "done": 2, "unavailable": 1, "idle": 0}
_EVENT_STATES = {
    "SessionStart": "idle",
    "Interrupt": "idle",
    "UserPromptSubmit": "working",
    "PreToolUse": "working",
    # PostToolUse is what moves a pane from waiting back to working once
    # a permission prompt is answered and the tool actually runs.
    "PostToolUse": "working",
    # A failed tool also answers its permission prompt; the agent carries on.
    "PostToolUseFailure": "working",
    # Auto mode refused the call; the agent carries on.
    "PermissionDenied": "working",
    "PermissionRequest": "waiting",
    "Stop": "done",
    # Claude sends this instead of Stop when the turn ends on an API error.
    "StopFailure": "done",
    "SessionEnd": "end",
}
_WAITING_NOTIFICATIONS = ("permission_prompt", "elicitation_dialog")


def event_state(payload):
    """Hook payload -> idle/working/waiting/done, "end" (drop the pane), or
    None for events that say nothing about status (e.g. idle_prompt)."""
    event = payload.get("hook_event_name") if isinstance(payload, dict) else None
    if event == "Notification":
        return "waiting" if payload.get("notification_type") in _WAITING_NOTIFICATIONS else None
    return _EVENT_STATES.get(event)


def _agents_dir(name):
    return os.path.join(store.session_dir(name), "agents")


def attached_pane(session_id):
    """(zellij session, pane) of the newest `claude attach <id>` client for
    this Claude session, else None.

    A background job's own environment is from wherever it was launched; the
    pane the user is actually watching it from is the attach client's. The
    client's <id> is a prefix of the full session id (8+ chars)."""
    if not session_id:
        return None
    best = None
    try:
        pids = proc_info.pids()
    except OSError:
        return None
    for pid in pids:
        try:
            argv = proc_info.argv(pid)
            if not argv or "claude" not in os.path.basename(argv[0]) or "attach" not in argv:
                continue
            ident = next((a for a in argv[argv.index("attach") + 1:] if a and not a.startswith("-")), "")
            if len(ident) < 8 or not session_id.startswith(ident):
                continue
            env = proc_info.environ(pid)
            session, pane = env.get("ZELLIJ_SESSION_NAME"), env.get("ZELLIJ_PANE_ID")
            if not (store.valid_name(session) and pane and PANE_RE.match(pane)):
                continue
            started = proc_info.start(pid)
            if started is None:
                continue
            start = started[0]
        except (OSError, ValueError, IndexError):
            continue
        if best is None or start > best[0]:
            best = (start, session, pane)
    return best[1:] if best else None


def _is_pane_record(filename):
    """agents/<pane>.json: a pane's status (not its .prompt.json, .tool.json, .signals.json or .seq)."""
    return filename.endswith(".json") and bool(PANE_RE.match(filename[:-len(".json")]))


def reported_panes(name):
    """Panes with a status record, i.e. whose agent has run at least one hook."""
    try:
        return sorted(f[:-len(".json")] for f in os.listdir(_agents_dir(name)) if _is_pane_record(f))
    except FileNotFoundError:
        return []


def _drop_elsewhere(agent_session, keep_path):
    """An agent session lives in one pane: remove its entries anywhere else
    (a background job re-attached from a different pane)."""
    root = store.sessions_root()
    try:
        names = os.listdir(root)
    except FileNotFoundError:
        return
    for name in names:
        adir = os.path.join(root, name, "agents")
        if not store.valid_name(name) or not os.path.isdir(adir):
            continue
        for f in os.listdir(adir):
            path = os.path.join(adir, f)
            if path == keep_path or not _is_pane_record(f):
                continue
            try:
                entry = json.loads(store._read(path))
            except ValueError:
                continue
            if entry.get("session_id") == agent_session:
                for stale in (path, path[:-len(".json")] + ".prompt.json", path[:-len(".json")] + ".tool.json"):
                    with contextlib.suppress(FileNotFoundError):
                        os.unlink(stale)


def _pid_alive(pid):
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def record_agent_event(name, pane, agent, payload, pid):
    """Record one hook event of the agent in PANE. A killed agent's last hook runs after the kill archived the
    session folder, so a hook never makes that folder (the gateway does, at session start): FileNotFoundError."""
    if not PANE_RE.match(str(pane)):
        raise ValueError("invalid pane id: %r" % (pane,))
    if agent not in AGENTS:
        raise ValueError("unknown agent: %r" % (agent,))
    state = event_state(payload)
    if state is None:
        return
    with store._locked(name, create=False):
        adir = _agents_dir(name)
        path = os.path.join(adir, "%s.json" % pane)
        now = time.time()
        store._atomic_write(os.path.join(store.session_dir(name), "activity.json"), json.dumps({"at": now}) + "\n")
        _ensure_agents_dir(adir)
        _update_prompt_safely(name, str(pane), agent, payload)
        if state == "end":
            with contextlib.suppress(FileNotFoundError):
                os.unlink(path)
            return
        prev = json.loads(store._read(path) or "{}")
        same = prev.get("state") == state and prev.get("agent") == agent
        entry = {
            "agent": agent,
            "state": state,
            "since": prev.get("since", now) if same else now,
            "pid": int(pid),
            "pid_start": agent_process.identity(pid),
            "source": "hook",
            "acked": prev.get("acked", False) if same else False,
            "session_id": payload.get("session_id", ""),
            "updated_at": now,
            "cwd": payload.get("cwd", "") if isinstance(payload.get("cwd", ""), str) else "",
            "transcript_path": payload.get("transcript_path", "") if isinstance(payload.get("transcript_path", ""), str) else "",
            "version": _harness_version(prev, agent, payload),
        }
        store._atomic_write(path, json.dumps(entry) + "\n")
        _write_resume(name, entry, payload)
    if entry["session_id"]:
        _drop_elsewhere(entry["session_id"], path)


def record_lifecycle_event(name, pane, agent, event, pid):
    """Record one normalized lifecycle EVENT from AGENT's managed extension. The pane record,
    resume record and state names are the same ones the hooks write."""
    if not PANE_RE.match(str(pane)):
        raise ValueError("invalid pane id: %r" % (pane,))
    if agent not in AGENTS:
        raise ValueError("unknown agent: %r" % (agent,))
    state = lifecycle.state(event)
    with store._locked(name, create=False):
        adir = _agents_dir(name)
        path = os.path.join(adir, "%s.json" % pane)
        now = time.time()
        store._atomic_write(os.path.join(store.session_dir(name), "activity.json"), json.dumps({"at": now}) + "\n")
        _ensure_agents_dir(adir)
        if state == "end":
            with contextlib.suppress(FileNotFoundError):
                os.unlink(path)
            return
        prev = json.loads(store._read(path) or "{}")
        if state is None:
            _update_lifecycle_model(name, prev, event, now)
            return
        same = prev.get("state") == state and prev.get("agent") == agent
        entry = {
            "agent": agent,
            "state": state,
            "since": prev.get("since", now) if same else now,
            "pid": int(pid),
            "pid_start": agent_process.identity(pid),
            "source": "extension",
            "acked": prev.get("acked", False) if same else False,
            "session_id": event.get("session_id", ""),
            "updated_at": now,
            "cwd": event.get("cwd", ""),
            "transcript_path": event.get("transcript_path", ""),
            "version": prev.get("version", "") if prev.get("session_id") == event.get("session_id") else "",
        }
        store._atomic_write(path, json.dumps(entry) + "\n")
        _write_resume(name, entry, event)
    if entry["session_id"]:
        _drop_elsewhere(entry["session_id"], path)


def _update_lifecycle_model(name, prev, event, now):
    """A model change leaves the pane state alone but keeps the conversation's resume model current."""
    if not prev or prev.get("agent") != "pi" or not event.get("session_id"):
        return
    if prev.get("session_id") and prev["session_id"] != event["session_id"]:
        return
    updated = {**prev, "updated_at": now, "model": event.get("model", prev.get("model", ""))}
    _write_resume(name, updated, event)


def _ensure_agents_dir(adir):
    """Make ADIR in its session folder. The caller's lock does not stop a kill from archiving that folder,
    so this never makes the folder itself: FileNotFoundError."""
    if not os.path.isdir(adir):
        with contextlib.suppress(FileExistsError):
            os.mkdir(adir)
        store._hand_to_owner(adir)


def _harness_version(prev, agent, payload):
    """The agent's version, read from its transcript once per conversation (see hook_signals)."""
    if prev.get("version") and prev.get("session_id") == payload.get("session_id"):
        return prev["version"]
    return hook_signals.harness_version(agent, payload.get("transcript_path"))


# --- progress signals: sessions/<name>/agents/<pane>.signals.json ----------
# Subagents, compactions, tool failures, commit and PR checkpoints, todo counts
# and the agent's last words, for progress and graph views. The fields and
# their caps are in hook_signals.

def record_hook_signal(name, pane, agent, payload):
    """Keep PANE's signals in step with one hook event. A session folder that is gone stays gone:
    FileNotFoundError."""
    if agent not in AGENTS:
        raise ValueError("unknown agent: %r" % (agent,))
    path = _pane_file(name, pane, ".signals.json")
    with store._locked(name, create=False):
        if payload.get("hook_event_name") == "SessionEnd":
            with contextlib.suppress(FileNotFoundError):
                os.unlink(path)
            return
        signals = hook_signals.update(store._load(path, {}), payload, time.time())
        if signals is not None:
            _ensure_agents_dir(_agents_dir(name))
            store._atomic_write(path, json.dumps(signals) + "\n")


# --- pending prompts: sessions/<name>/agents/<pane>.prompt.json -------------
# What a waiting pane waits for (a question, a plan, a permission, folder
# trust), so the dashboard can show and answer it. The hook writes it on
# PermissionRequest and removes it on the event that resolves it. Next to it:
# <pane>.seq, a counter that makes every prompt id new, and <pane>.tool.json,
# the tools started since the last PostToolUse (PermissionRequest doesn't name
# its tool_use_id, so it comes from the matching PreToolUse).

PROMPT_TYPES = ("question", "plan", "permission", "trust", "input")
CONTEXT_MAX = 2048
PLAN_MAX = 65536
INPUT_PREVIEW_MAX = 4096
STRING_MAX = 2048
TRANSCRIPT_TAIL = 262144
_RECENT_TOOLS = 8
_PROMPT_CLEARING = ("UserPromptSubmit", "Stop", "StopFailure", "SessionEnd", "Interrupt", "SessionStart")


def _pane_file(name, pane, suffix):
    if not PANE_RE.match(str(pane)):
        raise ValueError("invalid pane id: %r" % (pane,))
    return os.path.join(_agents_dir(name), "%s%s" % (pane, suffix))


def read_prompt(name, pane):
    """PANE's pending prompt record, or None. An `answering` claim whose lease ran
    out reads as `pending` again, so a lost answer doesn't hide the prompt."""
    record = store._load(_pane_file(name, pane, ".prompt.json"), {})
    if not record.get("id"):
        return None
    if record.get("status") == "answering" and record.get("lease_until", 0) < time.time():
        record["status"] = "pending"
        record.pop("lease_until", None)
    return record


def _next_prompt_id(name, pane):
    path = _pane_file(name, pane, ".seq")
    try:
        seq = int(store._read(path).strip() or 0) + 1
    except ValueError:
        seq = 1
    store._atomic_write(path, "%d\n" % seq)
    return "%s-%d" % (pane, seq)


def _write_prompt_locked(name, pane, agent, kind, fields):
    record = {"id": _next_prompt_id(name, pane), "agent": agent, "type": kind, "created_at": time.time(),
              "agent_session_id": "", "tool_use_id": "", "source": "hook", "status": "pending",
              "template": prompt_templates.TEMPLATES.get(agent, ""),
              "choices": prompt_templates.choices(agent, kind), **fields}
    store._atomic_write(_pane_file(name, pane, ".prompt.json"), json.dumps(record) + "\n")
    return record


def write_prompt(name, pane, agent, kind, create=True, **fields):
    """Record a prompt seen without a hook (folder trust on screen, the Codex daemon). With CREATE False a
    session folder that is gone stays gone: FileNotFoundError."""
    if kind not in PROMPT_TYPES or agent not in AGENTS:
        raise ValueError("invalid prompt %s/%s" % (agent, kind))
    with store._locked(name, create):
        _ensure_agents_dir(_agents_dir(name))
        return _write_prompt_locked(name, str(pane), agent, kind, fields)


def clear_prompt(name, pane, prompt_id=None, create=True):
    """Remove PANE's prompt (only if its id is PROMPT_ID, when given); True if removed. With CREATE False a
    session folder that is gone stays gone: FileNotFoundError."""
    with store._locked(name, create):
        return _clear_prompt_locked(name, str(pane), prompt_id)


def _clear_prompt_locked(name, pane, prompt_id=None):
    path = _pane_file(name, pane, ".prompt.json")
    if prompt_id is not None and store._load(path, {}).get("id") != prompt_id:
        return False
    try:
        os.unlink(path)
    except FileNotFoundError:
        return False
    return True


# An answer claims its prompt for this long, renewed before each step; the
# record goes back to pending if neither a hook nor the answer touches it.
ANSWER_LEASE = 10


def claim_prompt(name, pane, prompt_id, lease=ANSWER_LEASE):
    """Claim PANE's prompt PROMPT_ID for one answer: ("claimed" | "stale" | "busy", record).

    stale: there is no prompt or it has another id (the record is the current one or None).
    busy: another answer holds the claim and its lease hasn't run out."""
    with store._locked(name):
        record = read_prompt(name, str(pane))
        if not record or record["id"] != prompt_id:
            return "stale", record
        if record.get("status") == "answering":
            return "busy", record
        record.update(status="answering", lease_until=time.time() + lease)
        store._atomic_write(_pane_file(name, pane, ".prompt.json"), json.dumps(record) + "\n")
        return "claimed", record


def renew_claim(name, pane, prompt_id, lease=ANSWER_LEASE):
    """Extend the claim on PROMPT_ID; False when the record moved on meanwhile."""
    with store._locked(name):
        record = store._load(_pane_file(name, pane, ".prompt.json"), {})
        if record.get("id") != prompt_id or record.get("status") != "answering":
            return False
        record["lease_until"] = time.time() + lease
        store._atomic_write(_pane_file(name, pane, ".prompt.json"), json.dumps(record) + "\n")
        return True


def release_claim(name, pane, prompt_id):
    """Put PROMPT_ID back to pending (an answer that typed nothing, or stopped part way)."""
    with store._locked(name):
        record = store._load(_pane_file(name, pane, ".prompt.json"), {})
        if record.get("id") != prompt_id:
            return False
        record["status"] = "pending"
        record.pop("lease_until", None)
        store._atomic_write(_pane_file(name, pane, ".prompt.json"), json.dumps(record) + "\n")
        return True


def _cap(text, limit):
    """TEXT cut to at most LIMIT UTF-8 bytes, never mid-character."""
    text = text if isinstance(text, str) else ""
    raw = text.encode()
    return text if len(raw) <= limit else raw[:limit].decode(errors="ignore") + "…"


def _cap_strings(value, limit=STRING_MAX):
    if isinstance(value, str):
        return _cap(value, limit)
    if isinstance(value, list):
        return [_cap_strings(v, limit) for v in value]
    if isinstance(value, dict):
        return {str(k): _cap_strings(v, limit) for k, v in value.items()}
    return value


def _input_preview(tool_input):
    """The tool input with long strings cut, or a cut JSON string when it's still big."""
    preview = _cap_strings(tool_input if isinstance(tool_input, dict) else {}, INPUT_PREVIEW_MAX)
    text = json.dumps(preview)
    return preview if len(text) <= INPUT_PREVIEW_MAX else {"preview": _cap(text, INPUT_PREVIEW_MAX)}


def _input_sig(tool_input):
    return hashlib.sha256(json.dumps(tool_input, sort_keys=True, default=str).encode()).hexdigest()[:16]


def _summary(tool, tool_input):
    for key in ("description", "file_path", "command", "url", "query"):
        if isinstance(tool_input.get(key), str) and tool_input[key]:
            return _cap(tool_input[key].strip().splitlines()[0] if tool_input[key].strip() else tool, 200)
    return tool


def _transcript_context(path):
    """The agent's last assistant text in the current turn, from its transcript.

    Best effort: the transcript is the agent's own format (Claude's JSONL entries,
    Codex's response_item lines); anything unreadable gives ""."""
    for entry in _transcript_tail(path):
        role, content = _transcript_message(entry)
        texts = _message_texts(content)
        if role == "assistant" and any(t.strip() for t in texts):
            return _cap("\n\n".join(t.strip() for t in texts if t.strip()), CONTEXT_MAX)
        if role == "user" and (isinstance(content, str) or texts):
            return ""  # reached the user's own message: nothing said in this turn
    return ""


def _transcript_tail(path):
    """The transcript's entries from the newest back, within TRANSCRIPT_TAIL bytes."""
    if not isinstance(path, str) or not os.path.isabs(path):
        return
    try:
        with open(path, "rb") as f:
            size = f.seek(0, os.SEEK_END)
            f.seek(max(0, size - TRANSCRIPT_TAIL))
            lines = f.read().split(b"\n")
    except OSError:
        return
    if size > TRANSCRIPT_TAIL:
        lines = lines[1:]  # the first line was cut by the seek
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            yield entry


def _message_texts(content):
    if not isinstance(content, list):
        return []
    return [c.get("text", "") for c in content if isinstance(c, dict)
            and c.get("type") in ("text", "output_text", "input_text")]


def _interrupted(path):
    """True when the transcript's last message is Claude's "[Request interrupted by
    user" marker. Esc fires no hook, so nothing else says the turn ended."""
    for entry in _transcript_tail(path):
        role, content = _transcript_message(entry)
        if role not in ("user", "assistant"):
            continue
        texts = [content] if isinstance(content, str) else _message_texts(content)
        return role == "user" and any(t.startswith("[Request interrupted by user") for t in texts)
    return False


def _transcript_message(entry):
    if entry.get("type") in ("assistant", "user") and isinstance(entry.get("message"), dict):
        return entry["type"], entry["message"].get("content")
    payload = entry.get("payload")
    if entry.get("type") == "response_item" and isinstance(payload, dict) and payload.get("type") == "message":
        return payload.get("role"), payload.get("content")
    return None, None


def _list(value):
    return value if isinstance(value, list) else []


def _prompt_fields(agent, tool, tool_input, payload):
    """(type, fields) of the record for a permission dialog on TOOL."""
    if agent == "claude" and tool == "AskUserQuestion":
        questions = [{"question": q.get("question", ""), "header": q.get("header", ""),
                      "multiSelect": bool(q.get("multiSelect")),
                      "options": [{"label": o.get("label", ""), "description": o.get("description", "")}
                                  for o in _list(q.get("options")) if isinstance(o, dict)]}
                     for q in _list(tool_input.get("questions")) if isinstance(q, dict)]
        return "question", {"question": {"questions": _cap_strings(questions)}}
    if agent == "claude" and tool == "ExitPlanMode":
        return "plan", {"plan": {"text": _cap(tool_input.get("plan", ""), PLAN_MAX),
                                 "path": _cap(tool_input.get("planFilePath", ""), 4096)}}
    suggestions = payload.get("permission_suggestions")
    return "permission", {"permission": {
        "tool": _cap(tool, 200), "summary": _summary(tool, tool_input), "input": _input_preview(tool_input),
        "suggestions": _cap_strings(suggestions[:8]) if isinstance(suggestions, list) else []}}


def _update_prompt_safely(name, pane, agent, payload):
    """Prompt capture is extra: a failure in it never costs the pane its state update."""
    try:
        _update_prompt(name, pane, agent, payload)
    except Exception:
        if os.environ.get("DEVBOX_STATUS_DEBUG"):
            traceback.print_exc()


def _update_prompt(name, pane, agent, payload):
    """Keep PANE's prompt record in step with one hook event; caller holds the lock."""
    event = payload.get("hook_event_name")
    tools_path = _pane_file(name, pane, ".tool.json")
    tools = store._load(tools_path, [])
    tool, tool_input = store._text(payload.get("tool_name")), payload.get("tool_input")
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    if event == "PreToolUse":
        tools = (tools + [{"id": store._text(payload.get("tool_use_id")), "name": tool,
                           "sig": _input_sig(tool_input)}])[-_RECENT_TOOLS:]
        store._atomic_write(tools_path, json.dumps(tools) + "\n")
        _clear_prompt_locked(name, pane)
    elif event in ("PostToolUse", "PostToolUseFailure", "PermissionDenied"):
        done = store._text(payload.get("tool_use_id"))
        store._atomic_write(tools_path, json.dumps([t for t in tools if t.get("id") != done]) + "\n")
        current = store._load(_pane_file(name, pane, ".prompt.json"), {})
        if current and current.get("tool_use_id") in ("", done):
            _clear_prompt_locked(name, pane)
    elif event in _PROMPT_CLEARING:
        _clear_prompt_locked(name, pane)
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tools_path)
    elif event == "PermissionRequest" or (
            event == "Notification" and payload.get("notification_type") == "permission_prompt"):
        current = store._load(_pane_file(name, pane, ".prompt.json"), {})
        if event == "Notification":
            # A dialog with no PermissionRequest before it: describe the newest tool.
            if current or not tools:
                return
            match = tools[-1]
        else:
            sig = _input_sig(tool_input)
            same = [t for t in tools if t.get("name") == tool]
            match = next((t for t in reversed(same) if t.get("sig") == sig), same[-1] if same else {})
            if current and current.get("tool_use_id") and current["tool_use_id"] == match.get("id"):
                return  # the same dialog reported twice
        if event == "Notification":
            tool = match.get("name", "")
        kind, fields = _prompt_fields(agent, tool, tool_input, payload)
        context = _transcript_context(payload.get("transcript_path"))
        _write_prompt_locked(name, pane, agent, kind, {
            **fields, "agent_session_id": store._text(payload.get("session_id")),
            "tool_use_id": store._text(match.get("id")), **({"context": context} if context else {})})


def _write_resume(name, entry, payload):
    """Remember the conversation to offer on Reconnect; caller holds the lock.

    Unlike the pane records this is never pruned with the agent's PID. A session
    spawned with an agent only remembers that agent (spawn.json); any other session
    remembers whichever agent spoke last.
    """
    if not entry["session_id"]:
        return
    spawned = json.loads(store._read(os.path.join(store.session_dir(name), "spawn.json")) or "{}")
    if spawned.get("agent") and spawned["agent"] != entry["agent"]:
        return
    model = store._text(payload.get("model")) if entry["agent"] == "pi" else ""
    store._atomic_write(os.path.join(store.session_dir(name), "resume.json"), json.dumps({
        "agent": entry["agent"], "session_id": entry["session_id"],
        "model": model or store._text(spawned.get("model")) or store._text(payload.get("model")),
        "effort": store._text(spawned.get("effort")), "autocompact": spawned.get("autocompact"),
        "permission_mode": _resume_permission_mode(name, entry, payload, spawned),
        **{k: store._text(spawned.get(k)) for k in PROVIDER_KEYS},
        "cwd": entry["cwd"], "updated_at": entry["updated_at"]}) + "\n")


def _resume_permission_mode(name, entry, payload, spawned):
    """The mode this conversation was last seen in. Not every report names one (the
    SessionStart Claude sends on resume doesn't), so an unnamed mode keeps the
    remembered one, and the mode it was spawned with only counts until then."""
    return (store._text(payload.get("permission_mode"))
            or _remembered_permission_mode(name, entry)
            or store._text(spawned.get("permission_mode")))


def _remembered_permission_mode(name, entry):
    """The recorded mode, if the record is for the same conversation as ENTRY."""
    resume = read_resume(name) or {}
    same = (resume.get("agent"), resume.get("session_id")) == (entry["agent"], entry["session_id"])
    return store._text(resume.get("permission_mode")) if same else ""


def write_spawn(name, spec):
    """Record what spawn launched so hooks know which agent is the session's primary one."""
    with store._locked(name):
        store._atomic_write(os.path.join(store.session_dir(name), "spawn.json"), json.dumps(
            {k: spec.get(k, "") for k in ("agent", "model", "effort", "permission_mode", "autocompact", *PROVIDER_KEYS)}) + "\n")


def read_spawn(name):
    """What spawn recorded for the session (see write_spawn); {} for one that was not spawned."""
    try:
        spawned = json.loads(store._read(os.path.join(store.session_dir(name), "spawn.json")) or "{}")
    except ValueError:
        return {}
    return spawned if isinstance(spawned, dict) else {}


def write_panes(name, spec):
    """Record the pane layout the session was created with, so resume and restore rebuild it. Apart from
    spawn.json, whose presence means the session was spawned with an agent."""
    with store._locked(name):
        store._atomic_write(os.path.join(store.session_dir(name), "panes.json"), json.dumps(spec) + "\n")


def read_panes(name):
    """The layout write_panes recorded, or None for a session without a usable one."""
    try:
        return pane_layouts.parse_spec(json.loads(store._read(os.path.join(store.session_dir(name), "panes.json")) or "null"))
    except ValueError:
        return None


def read_resume(name):
    """The remembered conversation (dict with a session_id), or None."""
    try:
        resume = json.loads(store._read(os.path.join(store.session_dir(name), "resume.json")) or "{}")
    except ValueError:
        return None
    if isinstance(resume, dict) and resume.get("agent") in AGENTS and store._text(resume.get("session_id")):
        return resume
    return None


def _drop_dead_agents(name, files):
    """Remove the pane records FILES, whose agents are gone, with what else was kept for those panes.
    A kill ends the agents just before it archives the folder, so the folder may be gone by now."""
    with contextlib.suppress(FileNotFoundError), store._locked(name, create=False):
        for f in files:
            for stale in (f, *(f[:-len(".json")] + suffix for suffix in (".prompt.json", ".tool.json", ".signals.json"))):
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(os.path.join(_agents_dir(name), stale))


def _record_daemon_agent(name, entry, previous, waiting_on, create):
    """Keep what the Codex daemon says of one pane: ENTRY when it differs from PREVIOUS, and the prompt it is
    WAITING_ON. With CREATE False nothing is kept for a session that has no folder."""
    try:
        if entry != previous:
            _save_daemon_agent(name, entry, create)
        _sync_daemon_prompt(name, entry["pane"], waiting_on, entry["session_id"], create)
    except FileNotFoundError:
        if create:
            raise


def _save_daemon_agent(name, entry, create):
    """Keep ENTRY, what the Codex daemon says of its pane, as that pane's record."""
    with store._locked(name, create):
        adir = _agents_dir(name)
        _ensure_agents_dir(adir)
        store._atomic_write(os.path.join(adir, entry["pane"] + ".json"), json.dumps(entry) + "\n")
        _write_resume(name, entry, {})


def session_status(name, discovered=None, create=True):
    """{state, agents}: agents sorted by pane, dead agent processes dropped.

    DISCOVERED is agent_process.processes() when the caller already walked /proc
    (the status hub does once per second for every session). What the Codex daemon says
    is recorded in the session folder; with CREATE False only if there is one, since the
    session may have ended meanwhile."""
    adir = _agents_dir(name)
    try:
        files = sorted(f for f in os.listdir(adir) if _is_pane_record(f))
    except FileNotFoundError:
        files = []
    agents, dead = [], []
    for f in files:
        try:
            entry = json.loads(store._read(os.path.join(adir, f)))
        except ValueError:
            continue
        if (not _pid_alive(entry.get("pid", 0)) or
                (entry.get("pid_start") is not None and
                 agent_process.identity(entry["pid"]) != entry["pid_start"])):
            dead.append(f)
            continue
        entry["pane"] = f[:-len(".json")]
        if entry.get("agent") == "claude" and entry.get("state") == "working" and _interrupted(entry.get("transcript_path")):
            entry["state"] = "idle"
        agents.append(entry)
    if dead:
        _drop_dead_agents(name, dead)
    if discovered is None:
        discovered = agent_process.processes()
    records = codex_daemon.threads() if any(p["agent"] == "codex" and p["session"] == name for p in discovered) else []
    for process in discovered:
        if process["session"] != name or process["agent"] != "codex":
            continue
        thread = codex_daemon.match(process, discovered, records)
        if not thread:
            continue
        previous = next((a for a in agents if a["pane"] == process["pane"] and a["agent"] == "codex"), {})
        state = codex_daemon.state(thread)
        if state == "idle" and previous.get("source") == "daemon" and previous.get("state") in ("working", "waiting", "done"):
            state = "done"
        now = time.time()
        entry = {"agent": "codex", "pane": process["pane"], "state": state,
                 "pid": process["pid"], "pid_start": process["pid_start"], "session_id": thread["id"],
                 "cwd": process["cwd"], "source": "daemon",
                 "since": previous.get("since", now) if previous.get("state") == state else now,
                 "updated_at": thread.get("updatedAt") or previous.get("updated_at", now),
                 "acked": previous.get("acked", False) if previous.get("state") == state else False}
        _record_daemon_agent(name, entry, previous, codex_daemon.waiting_on(thread), create)
        agents = [a for a in agents if a["pane"] != process["pane"] or a["agent"] != "codex"] + [entry]
    known = {(a["pane"], a["agent"]) for a in agents}
    agents.extend(a for a in agent_process.presence(name, discovered) if (a["pane"], a["agent"]) not in known)
    _attach_prompts(name, agents)
    _attach_signals(name, agents)
    agents.sort(key=lambda a: int(a["pane"]))

    def effective(a):
        return "idle" if a["state"] == "done" and a.get("acked") else a["state"]

    state = max((effective(a) for a in agents), key=STATE_PRIORITY.get, default="idle")
    resume = read_resume(name)
    return {"state": state, "agents": agents,
            **({"resume": {"agent": resume["agent"], "updated_at": resume.get("updated_at")}} if resume else {})}


def _sync_daemon_prompt(name, pane, waiting_on, thread_id, create):
    """Codex's daemon says the thread waits on an approval or on input: keep a typed
    record when no hook wrote one, and drop it once the daemon stops waiting."""
    current = read_prompt(name, pane)
    if waiting_on and not current:
        write_prompt(name, pane, "codex", waiting_on, create=create, source="daemon", agent_session_id=thread_id)
    elif not waiting_on and current and current.get("source") == "daemon":
        clear_prompt(name, pane, current["id"], create=create)


def _attach_signals(name, agents):
    """Put each pane's signals (hook_signals) on its agent entry, when they belong to the
    conversation that agent is in now."""
    for agent in agents:
        if not PANE_RE.match(str(agent.get("pane"))):
            continue
        signals = store._load(_pane_file(name, agent["pane"], ".signals.json"), {})
        if signals and signals.get("session_id") == agent.get("session_id"):
            agent["signals"] = signals


def _attach_prompts(name, agents):
    """Put each pane's prompt record on its agent entry. A record seen on screen
    (folder trust) may come before the agent's first hook; it gets an entry of its own."""
    try:
        panes = sorted(f[:-len(".prompt.json")] for f in os.listdir(_agents_dir(name)) if f.endswith(".prompt.json"))
    except FileNotFoundError:
        return
    for pane in panes:
        if not PANE_RE.match(pane):
            continue
        record = read_prompt(name, pane)
        if not record:
            continue
        owner = next((a for a in agents if a["pane"] == pane and a["agent"] == record.get("agent")), None)
        if owner is None and record.get("source") == "screen":
            owner = {"agent": record.get("agent"), "pane": pane, "state": "waiting", "source": "screen",
                     "since": record.get("created_at", 0), "acked": False}
            agents.append(owner)
        if owner is None:
            continue  # its agent is gone; the next hook in this pane replaces it
        owner["prompt"] = record
        if record.get("source") == "screen":
            owner["state"] = "waiting"


def ack_done(name):
    """Mark every pane's "done" as seen (the tab was viewed)."""
    adir = _agents_dir(name)
    if not os.path.isdir(adir):
        return
    with store._locked(name):
        for f in os.listdir(adir):
            if not _is_pane_record(f):
                continue
            path = os.path.join(adir, f)
            try:
                entry = json.loads(store._read(path))
            except ValueError:
                continue
            if entry.get("state") == "done" and not entry.get("acked"):
                entry["acked"] = True
                store._atomic_write(path, json.dumps(entry) + "\n")
