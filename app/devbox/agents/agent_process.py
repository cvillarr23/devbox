"""Agent identity. Read process metadata, never transcripts or prompts."""
import os
import time

from devbox.agents import proc_info


def identity(pid):
    found = proc_info.start(pid)
    return found[0] if found else None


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
            executable = os.path.basename(argv[0])
            agent = executable if executable in ("codex", "claude") else None
            if executable in ("node", "nodejs") and len(argv) > 1:
                if "/@openai/codex/" in argv[1]:
                    agent = "codex"
                elif "/@anthropic-ai/claude-code/" in argv[1]:
                    agent = "claude"
            if not agent or any(a in ("app-server", "exec-server", "--managed-daemon") for a in argv[1:]):
                continue
            env = proc_info.environ(pid)
            session, pane = env.get("ZELLIJ_SESSION_NAME"), env.get("ZELLIJ_PANE_ID")
            if not session or not pane or not pane.isdigit():
                continue
            started = proc_info.start(pid)
            if started is None:
                continue
            resumed = ""
            if "resume" in argv:
                following = argv[argv.index("resume") + 1:]
                if following and not following[0].startswith("-"):
                    resumed = following[0]
            found.append({"agent": agent, "pid": pid, "pid_start": started[0],
                          "session": session, "pane": pane, "cwd": proc_info.cwd(pid),
                          "resumed": resumed, "fresh": not any(a in ("resume", "fork", "agents") for a in argv[1:]),
                          "started_at": started[1]})
        except (OSError, ValueError, IndexError):
            continue
    # Native binaries can be children of npm launchers: prefer the newest
    # process in each pane without presenting both as separate agents.
    unique = {}
    for item in sorted(found, key=lambda p: p["pid_start"]):
        unique[item["session"], item["pane"], item["agent"]] = item
    return list(unique.values())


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
    now = time.time()
    return [{**p, "state": "unavailable", "since": p.get("started_at") or now, "acked": False,
             "session_id": p["resumed"], "source": "process"}
            for p in (processes() if discovered is None else discovered) if p["session"] == name]
