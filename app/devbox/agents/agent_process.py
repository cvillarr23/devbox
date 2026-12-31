"""Agent identity. Read process metadata, never transcripts or prompts."""
import os
import time

from devbox.agents import proc_info


def identity(pid):
    found = proc_info.start(pid)
    return found[0] if found else None


def agent_for_argv(argv):
    """The harness an argv names, or None. Pure, so diagnostics and tests can check detection."""
    if not argv:
        return None
    executable = os.path.basename(argv[0])
    agent = executable if executable in ("codex", "claude", "pi") else None
    if executable in ("node", "nodejs") and len(argv) > 1:
        script = argv[1]
        if "/@openai/codex/" in script:
            agent = "codex"
        elif "/@anthropic-ai/claude-code/" in script:
            agent = "claude"
        elif ("/@earendil-works/pi-coding-agent/" in script or script.endswith("/node_modules/.bin/pi")
              or "/pi/agent/install/" in script):
            agent = "pi"
    if not agent or any(a in ("app-server", "exec-server", "--managed-daemon") for a in argv[1:]):
        return None
    return agent


def processes():
    found = []
    try:
        pids = proc_info.pids()
    except OSError:
        return []
    for pid in pids:
        try:
            argv = proc_info.argv(pid)
            if not argv:
                continue
            agent = agent_for_argv(argv)
            if not agent:
                continue
            if agent == "pi" and _pi_helper(argv):
                continue
            env = proc_info.environ(pid)
            session, pane = env.get("ZELLIJ_SESSION_NAME"), env.get("ZELLIJ_PANE_ID")
            if not session or not pane or not pane.isdigit():
                continue
            started = proc_info.start(pid)
            if started is None:
                continue
            resumed = _resumed(argv, agent)
            fresh = (not any(a in ("resume", "fork", "agents") for a in argv[1:]) if agent != "pi"
                     else _pi_fresh(argv))
            found.append({"agent": agent, "pid": pid, "pid_start": started[0],
                          "session": session, "pane": pane, "cwd": proc_info.cwd(pid),
                          "resumed": resumed, "fresh": fresh, "started_at": started[1]})
        except (OSError, ValueError, IndexError):
            continue
    # Native binaries can be children of npm launchers: prefer the newest
    # process in each pane without presenting both as separate agents.
    unique = {}
    for item in sorted(found, key=lambda p: p["pid_start"]):
        unique[item["session"], item["pane"], item["agent"]] = item
    return list(unique.values())


def _pi_fresh(argv):
    """Whether a Pi process starts a new conversation instead of resuming one."""
    flags = ("--session", "--resume", "-r", "--continue", "-c", "--fork")
    return not any(flag in argv[1:] or any(a.startswith(flag + "=") for a in argv[1:]) for flag in flags)


def _pi_helper(argv):
    """A print/RPC Pi (a subagent or a scripted run), not the pane's interactive agent."""
    if any(a in ("-p", "--print") for a in argv[1:]):
        return True
    for i, arg in enumerate(argv[1:], 1):
        if arg == "--mode" and i + 1 < len(argv) and argv[i + 1] in ("json", "rpc", "text"):
            return True
        if arg.startswith("--mode=") and arg.split("=", 1)[1] in ("json", "rpc", "text"):
            return True
    return False


def _resumed(argv, agent):
    """The conversation id in ARGV, whatever flag this harness uses to name it."""
    if agent == "pi":
        for flag in ("--session", "--session-id"):
            if flag in argv:
                following = argv[argv.index(flag) + 1:]
                if following and not following[0].startswith("-"):
                    return following[0]
            for arg in argv[1:]:
                if arg.startswith(flag + "="):
                    return arg.split("=", 1)[1]
        return ""
    if "resume" in argv:
        following = argv[argv.index("resume") + 1:]
        if following and not following[0].startswith("-"):
            return following[0]
    return ""


def locate(agent, payload, session=None, pane=None):
    candidates = [p for p in processes() if p["agent"] == agent]
    if session and pane:
        candidates = [p for p in candidates if (p["session"], p["pane"]) == (session, pane)]
    else:
        sid = payload.get("session_id")
        exact = [p for p in candidates if sid and p["resumed"] == sid]
        candidates = exact or [p for p in candidates if p["cwd"] == payload.get("cwd")]
    return candidates[0] if len(candidates) == 1 else None


def presence(name, discovered=None):
    """Panes whose interactive agent process devbox found but no hook has reported yet.

    Pi has no hook configuration, so a manual Pi without the managed extension is still
    known only by its process. It is taken as idle so devbox can wake it (the wake line
    points it at the CLI inbox); the extension replaces this record with real states."""
    now = time.time()
    return [{**p, "state": "idle" if p["agent"] == "pi" else "unavailable",
             "since": p.get("started_at") or now, "acked": False,
             "session_id": p["resumed"], "source": "process"}
            for p in (processes() if discovered is None else discovered) if p["session"] == name]
