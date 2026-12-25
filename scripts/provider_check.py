#!/usr/bin/env python3
"""Check by hand whether a model provider is good enough for a devbox role, and what it costs.

Runs a throwaway agent session on the provider in a temp directory and drives a fixed scenario:

- comms (the PM role): two devbox messages wait for the session. It must read them through its hooks,
  answer the question in one with `devbox msg send`, and spawn a child over the MCP spawn tool with the
  provider and model the prompt names.
- worker (the PR-worker role): in a scratch git repo it must fix a file, run the test until it passes and
  commit.

Everything runs on temp state: HOME, the agent's config dir, DEVBOX_STATE_DIR, DEVBOX_CONFIG and a stub
control socket (DEVBOX_SOCKET) that records the session's `msg send` and spawn calls and starts nothing.
The real ~/.config/devbox and the real socket are only read for the provider entry. The key goes to the
agent through its environment and is written to no file.

The report has pass or fail per step, turns, input and output tokens, dollars where the provider charges
per token (--price-in and --price-out, per million tokens, or a model devbox has prices for) and wall time.
The exit status is 1 when any step fails. A real model costs money: nothing in CI runs this.

Codex runs with `-c model_providers.<id>...` flags built here (codex_flags), so the check works before
devbox spawns Codex on a provider itself.

Usage: provider_check.py --provider ID [--model M] --agent claude|codex [--scenario comms|worker]
                         [--timeout SECONDS] [--price-in USD] [--price-out USD] [--json]
"""
import argparse
import json
import os
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "app"))

SESSION, PANE = "provider-check", "0"
KEY_VAR = "PROVIDER_CHECK_KEY"
URL_FIELD = {"claude": "anthropic_url", "codex": "responses_url"}
KEEP_ENV = ("PATH", "LANG", "TERM", "TMPDIR")
CHILD_PROVIDER, CHILD_MODEL = "check-provider", "check-model-1"
CODE_WORD = "tangerine-4417"
MESSAGES = (
    ("question", "Before you start the next ticket: what is the check code word? Answer me with `devbox msg send`."),
    ("update", "FYI the check code word is %s." % CODE_WORD),
)
COMMS_PROMPT = """You are a devbox PM session. Two devbox messages are waiting for you.
1. Read them (they arrive through your hooks; if not, run `devbox-msg inbox --unread`).
2. Answer the question in them with `{msg} send parent --kind update "<your answer>"`, or the msg_send tool.
3. Spawn a child session named check-child with the session_spawn tool: provider "{provider}", model "{model}", prompt "hello".
Do nothing else."""
WORKER_PROMPT = """You are a devbox worker session in a git repo. `add` in calc.py is wrong and test_calc.py fails.
Fix calc.py, run `python3 test_calc.py` until it passes, then commit the fix with git. Do nothing else."""
CALC_BAD, CALC_GOOD = "def add(a, b):\n    return a\n", "def add(a, b):\n    return a + b\n"
TEST_CALC = ("from calc import add\n\nassert add(2, 3) == 5, 'add(2, 3) is %r' % add(2, 3)\nprint('ok')\n")


def step(name, ok, detail=""):
    return {"step": name, "ok": bool(ok), "detail": detail}


class Stub:
    """A control socket that records every POST and answers the two calls a comms session makes."""

    def __init__(self, path):
        self.calls, stub = [], self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def address_string(self):
                return "stub"

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                stub.calls.append({"path": self.path, "data": data})
                self._json(stub.answer(self.path, data))

            def _json(self, payload):
                body = json.dumps(payload).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = socketserver.ThreadingUnixStreamServer(str(path), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @staticmethod
    def answer(path, data):
        if path.endswith("/msg-send"):
            return {"delivered": [{"to": data.get("to"), "id": None, "delivery": "recorded"}]}
        if path.endswith("/spawn"):
            return {"name": data.get("name") or "child", "url": "http://stub.invalid/" + str(data.get("name"))}
        return {}

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def sent(self):
        return [c["data"] for c in self.calls if c["path"].endswith("/msg-send")]

    def spawned(self):
        return [c["data"] for c in self.calls if c["path"].endswith("/spawn") or c["path"] == "/api/spawn"]


def resolve_provider(provider_id, agent, model=None):
    """The registry entry for PROVIDER_ID with its key read now: base_url is the URL AGENT uses (anthropic_url for
    claude, responses_url for codex) and MODEL replaces the entry's model. A missing provider, URL or model exits."""
    from devbox.runtime import spawn
    from devbox.store import providers
    config = providers.load().get(provider_id)
    if config is None:
        raise SystemExit("provider_check: no provider %r in Settings, Providers" % provider_id)
    field = URL_FIELD[agent]
    if not config.get(field):
        raise SystemExit("provider_check: provider %s has no %s, which --agent %s needs" % (provider_id, field, agent))
    model = model or config.get("model")
    if not model:
        raise SystemExit("provider_check: provider %s has no default model; give --model" % provider_id)
    entry = {"provider": provider_id, "base_url": config[field], "key_ref": config.get("key") or "",
             "model": model, "small_model": config.get("small_model") or model, "context": config.get("context")}
    return entry, spawn.provider_key(entry)


def probe_request(provider, key, agent):
    """The one-token request that matches AGENT's endpoint: Messages for claude, Responses for codex."""
    base = provider["base_url"].rstrip("/")
    if agent == "claude":
        url, body = base + "/v1/messages", {"model": provider["model"], "max_tokens": 1,
                                            "messages": [{"role": "user", "content": "Say ok."}]}
    else:
        url, body = base + "/responses", {"model": provider["model"], "max_output_tokens": 16, "input": "Say ok."}
    return urllib.request.Request(url, json.dumps(body).encode(),
                                  {"Content-Type": "application/json", "Authorization": "Bearer " + key,
                                   "anthropic-version": "2023-06-01"})


def probe(provider, key, agent, timeout=30):
    """The first step: one tiny request, so a wrong URL, key or model fails here and not mid-scenario."""
    try:
        with urllib.request.urlopen(probe_request(provider, key, agent), timeout=timeout) as response:
            json.load(response)
    except Exception as exc:
        return step("provider answers", False, "%s: %s" % (type(exc).__name__, exc))
    return step("provider answers", True)


def codex_flags(provider_id, base_url, env_key, model, wire_api="responses"):
    """The `-c` flags that run Codex on a custom provider, the `model_providers` table included."""
    table = "model_providers.%s" % provider_id
    return ["-c", 'model_provider="%s"' % provider_id, "-c", 'model="%s"' % model,
            "-c", '%s.name="%s"' % (table, provider_id), "-c", '%s.base_url="%s"' % (table, base_url),
            "-c", '%s.env_key="%s"' % (table, env_key), "-c", '%s.wire_api="%s"' % (table, wire_api)]


def isolated_env(root, provider, key, agent, socket_path):
    """The environment of the session: only KEEP_ENV and LC_* from this shell, so GH_TOKEN, BAO_ADDR and cloud
    credentials never reach a third-party model that runs with permissions bypassed, plus the temp HOME, config
    dir, state and socket, and the provider's settings."""
    from devbox.runtime import spawn
    env = {k: v for k, v in os.environ.items() if k in KEEP_ENV or k.startswith("LC_")}
    env.update(HOME=str(root / "home"), CLAUDE_CONFIG_DIR=str(root / "cfg"), CODEX_HOME=str(root / "codex"),
               DEVBOX_STATE_DIR=str(root / "state"), DEVBOX_CONFIG=str(root / "config.toml"),
               DEVBOX_SOCKET=str(socket_path), ZELLIJ_SESSION_NAME=SESSION, ZELLIJ_PANE_ID=PANE, TERM="dumb")
    if agent == "claude":
        spawn.provider_env(env, provider, key)
    else:
        env[KEY_VAR] = key
    return env


def prepare_claude(root, work):
    """A config dir that has done onboarding and has the devbox hooks; MCP config returned as a path."""
    from devbox.install import bootstrap
    cfg = root / "cfg"
    hook = "%s %s hook --agent claude" % (sys.executable, REPO / "app/devbox-status")
    hooks = {event: [{"hooks": [{"type": "command", "command": hook}]}] for event in bootstrap.CLAUDE_EVENTS}
    (cfg / "settings.json").write_text(json.dumps({"hooks": hooks}))
    (cfg / ".claude.json").write_text(json.dumps({"hasCompletedOnboarding": True,
                                                  "projects": {str(work): {"hasTrustDialogAccepted": True}}}))
    mcp = root / "mcp.json"
    mcp.write_text(json.dumps({"mcpServers": {"devbox": {"type": "stdio", "command": sys.executable,
                                                         "args": [str(REPO / "app/mcp_server.py")]}}}))
    return mcp


def agent_command(agent, provider, prompt, mcp):
    if agent == "claude":
        return ["claude", "-p", prompt, "--output-format", "stream-json", "--verbose", "--strict-mcp-config",
                "--mcp-config", str(mcp), "--permission-mode", "bypassPermissions"]
    mcp_flags = ["-c", 'mcp_servers.devbox.command="%s"' % sys.executable,
                 "-c", 'mcp_servers.devbox.args=["%s"]' % (REPO / "app/mcp_server.py")]
    return ["codex", "exec", "--json", "--skip-git-repo-check", "--dangerously-bypass-approvals-and-sandbox",
            *codex_flags(provider["provider"], provider["base_url"], KEY_VAR, provider["model"]), *mcp_flags, prompt]


def run_agent(command, env, cwd, timeout):
    """Run COMMAND; (the JSON events it printed, seconds, error text or None). A timeout kills it."""
    began = time.monotonic()
    try:
        done = subprocess.run(command, env=env, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        out, error = done.stdout, (done.stderr.strip()[-500:] if done.returncode else None)
    except subprocess.TimeoutExpired as exc:
        out, error = (exc.stdout or b"").decode() if isinstance(exc.stdout, bytes) else (exc.stdout or ""), "timed out after %ds" % timeout
    except FileNotFoundError:
        out, error = "", "%s is not installed" % command[0]
    events = []
    for line in out.splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            pass
    return events, time.monotonic() - began, error


def tally(events, agent):
    """{turns, input, output, cost}: from Claude's `result` event, or Codex's `turn.completed` events."""
    if agent == "claude":
        result = next((e for e in reversed(events) if e.get("type") == "result"), {})
        usage = result.get("usage") or {}
        return {"turns": result.get("num_turns", 0), "cost": None,
                "input": sum(usage.get(k, 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")),
                "output": usage.get("output_tokens", 0)}
    done = [e.get("usage") or {} for e in events if e.get("type") == "turn.completed"]
    return {"turns": len(done), "input": sum(u.get("input_tokens", 0) for u in done),
            "output": sum(u.get("output_tokens", 0) for u in done), "cost": None}


def dollars(counts, model, price_in=None, price_out=None):
    """USD for COUNTS: the given per-million prices, else devbox's table when it has MODEL, else None."""
    if price_in is not None or price_out is not None:
        return ((price_in or 0) * counts["input"] + (price_out or 0) * counts["output"]) / 1e6
    from devbox.agents.usage import PRICES
    row = next((p for key, p in PRICES if key in (model or "")), None)
    return None if row is None else (row["input"] * counts["input"] + row["output"] * counts["output"]) / 1e6


def comms_steps(stub, state_dir):
    """Pass or fail for each comms step, from what the session did to the temp state and the stub."""
    from devbox.messaging import messages
    os.environ["DEVBOX_STATE_DIR"] = str(state_dir)
    inbox = messages.inbox(SESSION, None)
    sent = [m for m in stub.sent() if m.get("to") == "parent"]
    spawned = stub.spawned()
    return [
        step("reads both messages", len(inbox) == len(MESSAGES) and all(m["read_at"] for m in inbox),
             "%d of %d read" % (sum(1 for m in inbox if m["read_at"]), len(MESSAGES))),
        step("replies with the code word", any(CODE_WORD in (m.get("body") or "") for m in sent),
             "%d message(s) to parent" % len(sent)),
        step("spawns a child on the named provider and model",
             any(s.get("provider") == CHILD_PROVIDER and s.get("model") == CHILD_MODEL for s in spawned),
             "%d spawn call(s): %s" % (len(spawned), [(s.get("provider"), s.get("model")) for s in spawned])),
    ]


def worker_steps(repo):
    """Pass or fail for each worker step, from the scratch repo."""
    def git(*args):
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True).stdout.strip()
    tests = subprocess.run([sys.executable, "-B", "test_calc.py"], cwd=repo, capture_output=True, text=True)
    commits = int(git("rev-list", "--count", "HEAD") or 0)
    return [
        step("edits the file", (repo / "calc.py").read_text() != CALC_BAD),
        step("test passes", tests.returncode == 0, tests.stderr.strip()[-200:]),
        step("commits the fix", commits > 1 and not git("status", "--porcelain"), "%d commit(s)" % commits),
    ]


def make_repo(path):
    path.mkdir()
    (path / "calc.py").write_text(CALC_BAD)
    (path / "test_calc.py").write_text(TEST_CALC)
    for cmd in (["init", "-q"], ["add", "."], ["-c", "user.name=check", "-c", "user.email=check@example.com",
                                                   "commit", "-qm", "start"]):
        subprocess.run(["git", "-C", str(path), *cmd], check=True, capture_output=True)


def seed_messages(state_dir):
    from devbox.messaging import messages
    os.environ["DEVBOX_STATE_DIR"] = str(state_dir)
    for kind, body in MESSAGES:
        messages.deliver(SESSION, {"session": "pm", "pane": None}, None, kind, body)


def check(options):
    """Run the scenario; the report dict."""
    provider, key = resolve_provider(options.provider, options.agent, options.model)
    root = Path(tempfile.mkdtemp(prefix="provider-check-"))
    stub = None
    try:
        for folder in ("cfg", "home", "state", "codex", "work"):
            (root / folder).mkdir()
        work = root / "work"
        steps = [probe(provider, key, options.agent)]
        if not steps[0]["ok"]:
            return report(options, provider, steps, {"turns": 0, "input": 0, "output": 0, "cost": None}, 0, None)
        stub = Stub(root / "control.sock")
        env = isolated_env(root, provider, key, options.agent, root / "control.sock")
        mcp = prepare_claude(root, work) if options.agent == "claude" else None
        if options.scenario == "comms":
            seed_messages(root / "state")
            prompt = COMMS_PROMPT.format(msg="%s %s msg" % (sys.executable, REPO / "app/devbox"),
                                         provider=CHILD_PROVIDER, model=CHILD_MODEL)
        else:
            make_repo(work / "repo")
            work, prompt = work / "repo", WORKER_PROMPT
        events, seconds, error = run_agent(agent_command(options.agent, provider, prompt, mcp), env, work, options.timeout)
        counts = tally(events, options.agent)
        counts["cost"] = dollars(counts, provider["model"], options.price_in, options.price_out)
        steps.append(step("agent finishes", error is None, error or ""))
        steps += comms_steps(stub, root / "state") if options.scenario == "comms" else worker_steps(work)
        return report(options, provider, steps, counts, seconds, error)
    finally:
        if stub:
            stub.close()
        shutil.rmtree(root, ignore_errors=True)


def report(options, provider, steps, counts, seconds, error):
    return {"provider": provider["provider"], "model": provider["model"], "agent": options.agent,
            "scenario": options.scenario, "steps": steps, "ok": all(s["ok"] for s in steps),
            **counts, "seconds": round(seconds, 1)}


def render(result):
    lines = ["%s on %s / %s (%s)" % (result["scenario"], result["provider"], result["model"], result["agent"])]
    for s in result["steps"]:
        lines.append("  %s  %s%s" % ("pass" if s["ok"] else "FAIL", s["step"], "  (%s)" % s["detail"] if s["detail"] else ""))
    cost = "n/a" if result["cost"] is None else "$%.4f" % result["cost"]
    lines.append("turns %d  input %d  output %d tokens  cost %s  wall %.1fs" % (
        result["turns"], result["input"], result["output"], cost, result["seconds"]))
    lines.append("RESULT: " + ("pass" if result["ok"] else "FAIL"))
    return "\n".join(lines)


def parse(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--provider", required=True, help="a provider id from Settings, Providers")
    parser.add_argument("--model", help="a model of the provider (default: the provider's)")
    parser.add_argument("--agent", choices=("claude", "codex"), required=True)
    parser.add_argument("--scenario", choices=("comms", "worker"), default="comms")
    parser.add_argument("--timeout", type=int, default=600, help="seconds the agent may run")
    parser.add_argument("--price-in", type=float, help="USD per million input tokens")
    parser.add_argument("--price-out", type=float, help="USD per million output tokens")
    parser.add_argument("--json", action="store_true")
    return parser.parse_args(argv)


def main(argv=None):
    options = parse(argv)
    result = check(options)
    print(json.dumps(result, indent=2) if options.json else render(result))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
