#!/usr/bin/env python3
"""Report Claude Code, Codex or Pi state for the devbox web UI (favicon, tab
title, dashboard badge, notifications).

  devbox-status hook --agent claude|codex   run from an agent hook; reads the
                                            hook JSON on stdin
  devbox-status pi-event                    normalized lifecycle event from the
                                            managed Pi extension
  devbox-status pi-boundary --boundary start|prompt|settle
                                            unread messages for a Pi boundary
  devbox-status show [--session NAME]       print the session's status JSON

Wired into /etc/claude-code/managed-settings.json and /etc/codex/requirements.toml; Pi uses
the managed extension loaded with --extension.
`hook` also delivers devbox messages: on SessionStart and UserPromptSubmit it
prints unread messages as additionalContext, and on Stop it blocks while
urgent ones are unread, through the agent's delivery adapter (devbox.messaging.adapters). It also injects the session's hand-off status, open Needs-me
items and closed-item notices (see devbox.messaging.hook_context). That JSON is the only thing it ever writes to stdout
(agents parse or inject hook stdout), and it always exits 0, so a bug here
can never break an agent. Set DEVBOX_STATUS_DEBUG=1 to see errors.
"""
import argparse
import contextlib
import json
import os
import signal
import sys
import traceback

from devbox.store import counter_spool  # noqa: E402
from devbox.agents import agent_state  # noqa: E402
from devbox.agents import lifecycle  # noqa: E402
from devbox.store import devbox_store as store  # noqa: E402
from devbox.store import counter_spool  # noqa: E402
from devbox.messaging import adapters, hook_context, messages  # noqa: E402
from devbox.widgets import todo  # noqa: E402
from devbox.agents import agent_process  # noqa: E402
from devbox.agents import proc_info  # noqa: E402
from devbox import hook_signals  # noqa: E402
from devbox.agents.current_session import detect, SessionDetectionError  # noqa: E402

SHELLS = {"sh", "bash", "dash", "zsh", "fish"}
SKILL_MAX = 128  # past the longest name the gateway keeps, so a cut name is never counted as another
# All of one mirror's gateway calls together. The hook is killed at 5 seconds (bootstrap's timeout), and
# messages are still to be delivered; a relayed call alone takes a second or two.
MIRROR_SECONDS = 4.0


class _OutOfTime(BaseException):
    """The mirror's time limit ran out. Not an Exception, so no handler on the way takes it for a failed call."""


def agent_pid():
    """The agent process: our first ancestor that isn't a shell wrapper
    (Claude Code runs hooks via `sh -c`; Codex runs them directly)."""
    pid = os.getppid()
    for _ in range(8):
        try:
            comm, ppid = proc_info.parent(pid)
        except (OSError, ValueError, IndexError):
            return pid
        if comm not in SHELLS or ppid <= 1:
            return pid
        pid = ppid
    return pid


def _foreign_claude(agent, process, session):
    """A Claude started outside devbox (no Zellij env, no attached pane) that matched a
    devbox agent only by cwd. On a target that is also the user's own machine, a
    Terminal claude in the same repo would otherwise report as that session's agent."""
    return agent == "claude" and not session and process["pid"] != agent_pid()


def cmd_hook(agent):
    payload = json.loads(sys.stdin.read() or "{}")
    if not isinstance(payload, dict):
        return
    # A background job reports to the pane it's attached from (`claude
    # attach <id>`), not the one it happened to be launched in.
    target = agent_state.attached_pane(payload.get("session_id")) if agent == "claude" else None
    session, pane = target or (os.environ.get("ZELLIJ_SESSION_NAME"), os.environ.get("ZELLIJ_PANE_ID"))
    process = agent_process.locate(agent, payload, session, pane)
    if process and _foreign_claude(agent, process, session):
        return
    if process:
        session, pane = process["session"], process["pane"]
    if not session or not pane or not store.valid_name(session):
        return
    agent_state.record_agent_event(session, pane, agent, payload, process["pid"] if process else agent_pid())
    _record_signals(agent, payload, session, pane)
    _record_spawn_time(agent, payload, session)
    _count_telemetry(payload, session)
    _mirror_todos(agent, payload, session, pane)
    _deliver_messages(agent, payload, session, pane)


def _record_signals(agent, payload, session, pane):
    """Progress signals (hook_signals). Extra: a failure never costs the pane its state update or the
    message delivery."""
    try:
        agent_state.record_hook_signal(session, pane, agent, payload)
    except Exception as exc:
        counter_spool.append_exception(session, "hook", exc)
        if os.environ.get("DEVBOX_STATUS_DEBUG"):
            traceback.print_exc()


def _record_spawn_time(agent, payload, session):
    """The first SessionStart of a spawned session adds its spawn time to the counter spool. Extra: a
    failure never costs the pane its state update or the message delivery."""
    if payload.get("hook_event_name") != "SessionStart":
        return
    try:
        seconds = hook_context.spawn_seconds(session)
        if seconds is not None:
            counter_spool.append(session, "perf.spawn_seconds", seconds, env_type="local", agent=agent)
    except Exception:
        if os.environ.get("DEVBOX_STATUS_DEBUG"):
            traceback.print_exc()


def _count_telemetry(payload, session):
    """Telemetry counters for the gateway, through the session's spool (counter_spool). Only a skill's
    name as the agent gave it is kept; the gateway names a private one other in what it sends. An MCP server is kept
    only as devbox or other. Extra, like the signals."""
    tool = payload.get("tool_name")
    try:
        if payload.get("hook_event_name") != "PreToolUse" or not isinstance(tool, str):
            return
        if tool == "Skill":
            counter_spool.append(session, "agent.skill", skill=_skill(payload.get("tool_input")))
        elif tool.startswith("mcp__"):
            counter_spool.append(session, "agent.mcp", server=_mcp_server(tool))
    except Exception:
        if os.environ.get("DEVBOX_STATUS_DEBUG"):
            traceback.print_exc()


def _skill(tool_input):
    skill = tool_input.get("skill") if isinstance(tool_input, dict) else None
    return skill[:SKILL_MAX] if isinstance(skill, str) else ""


def _mcp_server(tool):
    """devbox for devbox's own MCP server (`mcp__devbox__…`, or `mcp__plugin_devbox_devbox__…` through the
    plugin), else other: no other server's name is written."""
    return "devbox" if tool.split("__")[1] in hook_signals.DEVBOX_MCP_SERVERS else "other"


def _mirror_todos(agent, payload, session, pane=None):
    """The agent's plan (Claude's TodoWrite, Codex's update_plan), mirrored into the session's todo widget.
    Extra: a failure or a slow gateway never costs the pane its state update or the message delivery."""
    plan = _reported_plan(agent, payload)
    if plan is None:
        return
    src, steps = plan
    try:
        from devbox.cli import cli

        def call(action, **args):  # as this session, through the gateway (or the relay on a remote target)
            return cli.invoke(session, 'widget', {'action': action, 'session': session, 'pane': pane, **args})
        with _time_limit(MIRROR_SECONDS):
            cli.use_relay_without_socket()
            if _gateway_takes(call, session, src):
                todo.mirror_plan(call, src, steps)
    except (Exception, _OutOfTime) as exc:
        counter_spool.append_exception(session, "hook", exc)
        if os.environ.get("DEVBOX_STATUS_DEBUG"):
            traceback.print_exc()


@contextlib.contextmanager
def _time_limit(seconds):
    """Raise _OutOfTime in the block once SECONDS have passed. An alarm, as it also ends a socket read and
    the relay's wait, each with its own far longer timeout."""
    def expire(signum, frame):
        raise _OutOfTime('the todo mirror took over %ss' % seconds)
    previous = signal.signal(signal.SIGALRM, expire)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def _gateway_takes(call, session, src):
    """Whether the gateway accepts a plan from SRC; every one with a todo widget takes claude's. A yes is
    remembered in the session's folder: asking costs a round trip, which over a relay can use up the time
    one plan has, and the next one then needs none. The folder is never created here, since a killed agent's
    last hook would bring its ended session back; without it the gateway is asked again."""
    if src == "claude":
        return True
    marker = os.path.join(store.session_dir(session), "todo-takes-" + src)
    if os.path.exists(marker):
        return True
    if not todo.accepts_source(call, src):
        return False
    _remember(marker)
    return True


def _remember(marker):
    """Create the empty file MARKER, or nothing when it can't be written."""
    with contextlib.suppress(OSError):
        open(marker, "w").close()


def _reported_plan(agent, payload):
    """(src, steps) when this event reports the session agent's whole plan, else None. A Codex subagent's
    tool events carry `agent_id`: its plan is its own, not the session's."""
    if payload.get("hook_event_name") != "PostToolUse":
        return None
    tool_input = payload.get("tool_input")
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    if agent == "claude" and payload.get("tool_name") == "TodoWrite":
        return "claude", tool_input.get("todos")
    if agent == "codex" and payload.get("tool_name") == "update_plan" and not payload.get("agent_id"):
        return "codex", tool_input.get("plan")
    return None


def _state_text(payload, session, pane):
    """The structured-state injection for this event (see hook_context), or None. A failure here
    must not stop messages from being delivered."""
    event = payload.get("hook_event_name")
    try:
        if event == "SessionStart":
            hook_context.start_clock(session)
            hook_context.start_cursor(session)
            return hook_context.session_start(session)
        if event == "UserPromptSubmit":
            hook_context.start_clock(session)
            notices = [hook_context.needs_notice(session),
                       hook_context.context_notice(session, payload.get("transcript_path"))]
            return "\n".join(n for n in notices if n) or None
        if event == "Stop" and not payload.get("stop_hook_active"):
            return hook_context.journal_reminder(session)
    except Exception as exc:
        counter_spool.append_exception(session, "hook", exc)
        if os.environ.get("DEVBOX_STATUS_DEBUG"):
            traceback.print_exc()
    return None


def _deliver_messages(agent, payload, session, pane):
    """Unread messages and the structured state, rendered for this event by AGENT's delivery adapter."""
    adapter = adapters.for_agent(agent)
    text = _state_text(payload, session, pane)
    is_stop = payload.get("hook_event_name") == "Stop"
    state, reminder = (None, text) if is_stop else (text, None)
    unread = [messages.envelope(m) for m in messages.pending(session, pane)]
    output, delivered = adapter.hook_output(payload, unread, state, reminder)
    if delivered:
        output = _claimed_output(adapter, payload, unread, delivered, state, reminder, session, pane, output)
    if output:
        sys.stdout.write(json.dumps(output) + "\n")


def _claimed_output(adapter, payload, unread, delivered, state, reminder, session, pane, output):
    """OUTPUT, rebuilt for only the DELIVERED messages this hook marks read. Another hook process may have read the
    same unread list and acked first; the one that loses the ack must not inject or block on them again."""
    acked = set(messages.ack(session, pane, [m["id"] for m in delivered]))
    if acked == {m["id"] for m in delivered}:
        return output
    return adapter.hook_output(payload, [m for m in unread if m["id"] in acked], state, reminder)[0]


def _pi_target():
    """(session, pane) of the devbox session this bridge call runs in, or (None, None)."""
    session, pane = os.environ.get("ZELLIJ_SESSION_NAME"), os.environ.get("ZELLIJ_PANE_ID")
    if not session or not pane or not store.valid_name(session) or not agent_state.PANE_RE.match(pane):
        return None, None
    return session, pane


def cmd_pi_event():
    """Record one normalized lifecycle event from the managed Pi extension."""
    try:
        event = lifecycle.parse(json.loads(sys.stdin.read() or "{}"))
    except (ValueError, TypeError) as exc:
        print("devbox-status: invalid pi event: %s" % exc, file=sys.stderr)
        raise SystemExit(2)
    session, pane = _pi_target()
    if not session:
        return
    pid = agent_pid()
    try:
        agent_state.record_lifecycle_event(session, pane, "pi", event, pid)
    except FileNotFoundError:
        return
    payload = lifecycle.signal_payload(event)
    if payload:
        try:
            agent_state.record_hook_signal(session, pane, "pi", payload)
        except Exception as exc:
            counter_spool.append_exception(session, "hook", exc)
            if os.environ.get("DEVBOX_STATUS_DEBUG"):
                traceback.print_exc()
    if event["kind"] == "session_start":
        _record_spawn_time("pi", {"hook_event_name": "SessionStart"}, session)
    print(json.dumps({"ok": True}))


def cmd_pi_boundary(boundary):
    """Unread messages rendered for Pi's extension at BOUNDARY, acked before they are returned."""
    request = {}
    try:
        request = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        request = {}
    session, pane = _pi_target()
    if not session:
        print(json.dumps({"text": "", "hold": False, "delivered": []}))
        return
    payload = {
        "start": {"hook_event_name": "SessionStart"},
        "prompt": {"hook_event_name": "UserPromptSubmit"},
        "settle": {"hook_event_name": "Stop"},
    }[boundary]
    if isinstance(request, dict):
        for key in ("session_id", "cwd", "transcript_path", "model"):
            value = request.get(key)
            if isinstance(value, str) and value and "\0" not in value:
                payload[key] = value[:4096]
    state = None if boundary == "settle" else _state_text(payload, session, pane)
    reminder = _state_text(payload, session, pane) if boundary == "settle" else None
    adapter = adapters.for_agent("pi")
    unread = [messages.envelope(m) for m in messages.pending(session, pane)]
    text, delivered, hold = adapter.boundary_output(boundary, unread, state, reminder)
    if delivered:
        acked = set(messages.ack(session, pane, [e["id"] for e in delivered]))
        if acked != {e["id"] for e in delivered}:
            kept = [e for e in unread if e["id"] in acked]
            text, delivered, hold = adapter.boundary_output(boundary, kept, state, reminder)
    print(json.dumps({"text": text or "", "hold": bool(hold), "delivered": [e["id"] for e in delivered]}))


def main():
    p = argparse.ArgumentParser(prog="devbox-status", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    hp = sub.add_parser("hook")
    hp.add_argument("--agent", required=True, choices=agent_state.AGENTS)
    sub.add_parser("pi-event")
    bp = sub.add_parser("pi-boundary")
    bp.add_argument("--boundary", required=True, choices=adapters.BOUNDARIES)
    sp = sub.add_parser("show")
    sp.add_argument("--session", help="session name (default: automatic detection)")
    args = p.parse_args()

    if args.cmd == "show":
        try:
            session = detect(args.session)["session"]
        except SessionDetectionError as exc:
            p.error(str(exc))
        print(json.dumps(agent_state.session_status(session), indent=2))
        return
    if args.cmd == "pi-event":
        try:
            cmd_pi_event()
        except Exception:
            if os.environ.get("DEVBOX_STATUS_DEBUG"):
                traceback.print_exc()
        return
    if args.cmd == "pi-boundary":
        try:
            cmd_pi_boundary(args.boundary)
        except Exception:
            print(json.dumps({"text": "", "hold": False, "delivered": []}))
            if os.environ.get("DEVBOX_STATUS_DEBUG"):
                traceback.print_exc()
        return
    try:
        cmd_hook(args.agent)
    except Exception:
        if os.environ.get("DEVBOX_STATUS_DEBUG"):
            traceback.print_exc()


if __name__ == "__main__":
    main()
