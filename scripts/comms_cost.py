#!/usr/bin/env python3
"""Estimate how much of a devbox fleet's Claude usage goes to devbox comms.

Reads Claude Code transcripts (~/.claude/projects/*/*.jsonl), classifies each session as a PM
(it spawned a child) or a worker (its first prompt is a devbox spawn prompt), and attributes the
cost of every API call in API-equivalent USD, priced per model with devbox's own table
(`devbox.agents.usage.PRICES`: cache writes at 1.25x input for the 5-minute TTL and 2x for the
1-hour TTL, reads at the model's read price). List prices are a proxy for the usage-limit weight.

Buckets:
- episodes: the calls from one non-tool-result input (a human prompt, a devbox message wake, a
  background task notification) until the next one. `first` is the wake call alone, the least a
  wake costs; `whole` includes the work the agent then did.
- tool turns: calls whose only new input is the result of a comms tool (msg send/inbox/ack/who,
  devbox waits and prompts, and for PMs `gh pr view|checks`, `gh run`, until/while/sleep loops).
- content: comms text in context (comms skill bodies, injected messages, Stop blocks, the spawn
  prompt's protocol lines), at 2x when written and 0.1x on every later call until a compaction.

Usage: comms_cost.py [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--exclude TEXT] [--role pm|worker]
                     [--root ~/.claude/projects] [--json]
"""
import argparse
import collections
import glob
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
from devbox.agents import usage as prices  # noqa: E402

CHARS_PER_TOKEN = 3.8
DEFAULT_MODEL = "opus-5-5"
COMMS_SKILLS = {"devbox-comms", "devbox-pm", "devbox-ticket", "gh-pm-loop", "post-merge",
                "ship-session-prs", "devbox-msg", "devbox-spawn", "devbox-work-manager"}
NAMES = r"[A-Za-z0-9_-]+(, [A-Za-z0-9_-]+){0,2}( \+\d+ more)?"  # up to 3 session names, then `+N more`
NUDGE = re.compile(r"^\s*\d+ devbox messages?( from " + NAMES + r"( \([a-z]+(, [a-z]+)*\))?)?(: run devbox-msg inbox --unread)?\s*$")  # the command is dropped for agents with prompt hooks
TRUST_NOTE = "These are messages from other devbox sessions"
MSG_LINE = re.compile(r"^\[#\d+ [\d:]+ from=(\S+) kind=(\w+)\]")
SPAWN = re.compile(r"(^|[;&|\n]\s*)(\S*/)?(devbox-ticket\s|devbox spawn\s)")
MSG_CLI = re.compile(r"(^|[;&|\n]\s*)(\S*/)?devbox[- ]msg\s+(\w+)")
POLL_DEVBOX = re.compile(r"(^|[;&|\n]\s*)(\S*/)?(devbox-pm|devbox (wait|wait-ci|prompts|events|status)|wait-ci|pm_loop_status)\b")
POLL_GH = re.compile(r"gh pr (checks|view)|gh run (view|watch|list)")
LOOP = re.compile(r"\s*(until|while|sleep)\b")
SPAWN_PROTOCOL = ("Your parent is `", "Your parent PM session is", "You were spawned by devbox session")


def price_of(model, prompt=0):
    """Per-million-token prices for a call to MODEL with PROMPT input tokens, the default model's when the table has none."""
    return prices.price_of(model, prompt) or prices.price_of(DEFAULT_MODEL)


def cost(usage, model):
    """USD for one API call. Cache writes without a TTL split count as 1-hour writes."""
    price = price_of(model, context_size(usage))
    split = usage.get("cache_creation") or {}
    write_5m = split.get("ephemeral_5m_input_tokens", 0)
    write_1h = split.get("ephemeral_1h_input_tokens", 0) if split else usage.get("cache_creation_input_tokens", 0)
    return (usage.get("input_tokens", 0) * price["input"] + write_5m * price["write_5m"] + write_1h * price["write_1h"]
            + usage.get("cache_read_input_tokens", 0) * price["read"] + usage.get("output_tokens", 0) * price["output"]) / 1e6


def read_factor(model):
    """A cache read's price relative to a 1-hour cache write, for costing text kept in context."""
    price = price_of(model)
    return price["read"] / price["write_1h"]


def write_price(model, prompt=0):
    return price_of(model, prompt)["write_1h"] / 1e6


def context_size(usage):
    return usage.get("input_tokens", 0) + usage.get("cache_creation_input_tokens", 0) + usage.get("cache_read_input_tokens", 0)


def _cold(usage):
    """Whether the call found its cache expired: it wrote back most of its context instead of reading it."""
    return usage.get("cache_creation_input_tokens", 0) > 0.5 * max(1, context_size(usage))


def tokens(text):
    return len(text) / CHARS_PER_TOKEN


def text_of(content):
    if isinstance(content, str):
        return content
    parts = []
    for block in content or []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text":
            parts.append(block.get("text", ""))
        elif block.get("type") == "tool_result":
            parts.append(text_of(block.get("content")))
    return "".join(parts)


def tool_kind(block, role):
    """The comms bucket of a tool_use block, 'spawn', or None."""
    name, args = block["name"], block.get("input", {})
    command = args.get("command", "") if name == "Bash" else ""
    if name.startswith("mcp__devbox__msg_") or MSG_CLI.search(command):
        return "msg-tool"
    if name in ("mcp__devbox__session_wait", "mcp__devbox__session_prompts", "mcp__devbox__ci_wait") or POLL_DEVBOX.search(command):
        return "poll-devbox"
    if role == "pm" and command and (LOOP.match(command) or POLL_GH.search(command)):
        return "poll-gh"
    if name == "mcp__devbox__session_spawn" or SPAWN.search(command):
        return "spawn"
    return None


def load(path):
    rows = []
    with open(path) as f:
        for line in f:
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    return rows


def tool_uses(rows):
    return [b for o in rows if o.get("type") == "assistant" for b in o["message"].get("content", []) if b.get("type") == "tool_use"]


def first_prompt(rows):
    return next((o["message"]["content"] for o in rows if o.get("type") == "user" and not o.get("isMeta")
                 and isinstance(o["message"].get("content"), str)), "")


def role_of(rows):
    if any(tool_kind(b, "any") == "spawn" for b in tool_uses(rows)):
        return "pm"
    if any(marker in first_prompt(rows) for marker in SPAWN_PROTOCOL):
        return "worker"
    return "solo"


def _user_inputs(o, kinds_by_id, role):
    """(input class, comms content bucket or None, tokens) for one user record."""
    content = o["message"].get("content")
    if isinstance(content, str):
        if NUDGE.match(content):
            return [("wake", "nudge-prompt", tokens(content))]
        if o.get("isMeta") and content.startswith("Stop hook feedback") and "devbox" in content:
            return [("wake", "stop-block", tokens(content))]
        if content.startswith("<task-notification>"):
            return [("task", None, tokens(content))]
        if o.get("isMeta"):
            return [("meta", _skill_bucket(content), tokens(content))]
        return [("human", None, tokens(content))]
    out = []
    for block in content or []:
        if block.get("type") == "tool_result":
            kind = kinds_by_id.get(block.get("tool_use_id"))
            comms = kind if kind and kind != "spawn" else None
            out.append(("tool:" + (comms or "other"), comms, tokens(text_of([block]))))
        elif block.get("type") == "text":
            text = block.get("text", "")
            out.append(("meta" if o.get("isMeta") else "human", _skill_bucket(text) if o.get("isMeta") else None, tokens(text)))
    return out


def _skill_bucket(text):
    """'skill:<name>' when TEXT is a comms skill body Claude Code loaded, else None."""
    if not text.startswith("Base directory for this skill"):
        return None
    name = text.split("\n")[0].rstrip("/").split("/")[-1]
    return "skill:" + name if name in COMMS_SKILLS else None


def _attachment_inputs(a):
    if a.get("type") == "hook_additional_context":
        out = []
        for text in a.get("content", []):
            if text.startswith(TRUST_NOTE):
                out.append(("wake", "msg-inject", tokens(text)))
            elif "devbox" in text.lower() and "superpowers" not in text[:300]:
                out.append(("meta", "status-inject", tokens(text)))
        return out
    if a.get("type") == "queued_command":
        return [("human" if a.get("origin", {}).get("kind") == "human" else "task", None, 0)]
    return []


def _episode_trigger(classes):
    if "human" in classes:
        return "human"
    if "wake" in classes:
        return "message"
    if "task" in classes:
        return "task"
    return "other"


def _wake_kinds(texts):
    return [(m.group(1).split(":")[0], m.group(2)) for t in texts for line in t.split("\n") for m in [MSG_LINE.match(line)] if m]


def analyse(rows):
    role = role_of(rows)
    kinds_by_id, seen = {}, set()
    pending, live = [], collections.Counter()
    calls, episodes = [], []
    first = first_prompt(rows)
    if role == "worker":
        start = min(first.find(m) for m in SPAWN_PROTOCOL if m in first)
        pending.append(("human", "spawn-protocol", tokens(first[start:])))
    wake_texts = []
    for o in rows:
        kind = o.get("type")
        if kind == "system" and o.get("subtype") == "compact_boundary":
            live.clear()
        elif kind == "user":
            if isinstance(o["message"].get("content"), str) and "/clear</command-name>" in o["message"]["content"]:
                live.clear()
            if isinstance(o["message"].get("content"), str) and o.get("isMeta"):
                wake_texts.append(o["message"]["content"])
            pending += _user_inputs(o, kinds_by_id, role)
        elif kind == "attachment":
            a = o.get("attachment", {})
            if a.get("type") == "hook_additional_context":
                wake_texts += [t for t in a.get("content", []) if t.startswith(TRUST_NOTE)]
            pending += _attachment_inputs(a)
        elif kind == "assistant":
            message = o["message"]
            blocks = [b for b in message.get("content", []) if b.get("type") == "tool_use"]
            for b in blocks:
                kinds_by_id[b["id"]] = tool_kind(b, role)
            if message.get("id") in seen:
                if calls:
                    calls[-1]["tools"] += len(blocks)
                continue
            seen.add(message.get("id"))
            usage = message.get("usage") or {}
            model = message.get("model")
            call = {"w": cost(usage, model), "write": write_price(model, context_size(usage)), "read": read_factor(model), "ctx": context_size(usage), "cold": _cold(usage), "tools": len(blocks), "inputs": pending,
                    "wake": _wake_kinds(wake_texts) if any(c == "wake" for c, _, _ in pending) else None,
                    "carry": dict(live)}
            for _, bucket, size in pending:
                if bucket:
                    live[bucket] += size
            calls.append(call)
            classes = [c for c, _, _ in pending]
            if not episodes or (classes and not any(c.startswith("tool:") for c in classes)):
                episodes.append({"trigger": _episode_trigger(classes), "first": call["w"], "w": 0, "n": 0,
                                 "ctx": call["ctx"], "cold": call["cold"], "wake": call["wake"]})
            episodes[-1]["w"] += call["w"]
            episodes[-1]["n"] += 1
            pending, wake_texts = [], []
    return {"role": role, "calls": calls, "episodes": episodes, "tools": tool_uses(rows)}


def _tool_counts(sessions):
    counts = collections.Counter()
    send_kinds = collections.Counter()
    for s in sessions:
        for b in {b["id"]: b for b in s["tools"]}.values():
            name, args = b["name"], b.get("input", {})
            command = args.get("command", "") if name == "Bash" else ""
            if name.startswith("mcp__devbox__"):
                counts[name[len("mcp__devbox__"):]] += 1
            if name == "Skill" and args.get("skill") in COMMS_SKILLS:
                counts["skill " + args["skill"]] += 1
            m = MSG_CLI.search(command)
            if m:
                counts["msg " + m.group(3)] += 1
            if name == "mcp__devbox__msg_send":
                send_kinds[args.get("kind", "?")] += 1
            elif m and m.group(3) == "send":
                k = re.search(r"--kind[ =](\w+)", command)
                send_kinds[k.group(1) if k else "?"] += 1
            if "wait-ci" in command:
                counts["wait-ci"] += 1
            if s["role"] == "pm" and POLL_GH.search(command):
                counts["gh pr/run status"] += 1
            if s["role"] == "pm" and LOOP.match(command or "-"):
                counts["until/while/sleep"] += 1
    return counts, send_kinds


def summarise(sessions):
    calls = [c for s in sessions for c in s["calls"]]
    episodes = [e for s in sessions for e in s["episodes"]]
    total = sum(c["w"] for c in calls)
    by_trigger = collections.defaultdict(lambda: {"n": 0, "first": 0, "whole": 0, "calls": 0})
    for e in episodes:
        b = by_trigger[e["trigger"]]
        b["n"] += 1; b["first"] += e["first"]; b["whole"] += e["w"]; b["calls"] += e["n"]
    tool_turns = collections.defaultdict(lambda: {"n": 0, "w": 0})
    content = collections.Counter()
    for c in calls:
        results = [cls[5:] for cls, _, _ in c["inputs"] if cls.startswith("tool:")]
        if results and all(r != "other" for r in results):
            tool_turns[results[0]]["n"] += 1
            tool_turns[results[0]]["w"] += c["w"]
        for bucket, size in c["carry"].items():
            content[bucket] += size * c["write"] * c["read"]
        for _, bucket, size in c["inputs"]:
            if bucket:
                content[bucket] += size * c["write"]
    wakes = [e for e in episodes if e["trigger"] == "message"]
    wake_kinds = collections.Counter(k for e in wakes for k in {k for _, k in (e["wake"] or [])} or {"?"})
    idle_wakes = [c for c in calls if c["wake"] is not None and c["tools"] == 0]
    cold = [e for e in wakes if e["cold"]]
    warm = [e for e in wakes if not e["cold"]]
    tools, send_kinds = _tool_counts(sessions)
    return {
        "sessions": len(sessions), "calls": len(calls), "total_w": total,
        "episodes": dict(by_trigger), "tool_turns": dict(tool_turns), "content": dict(content),
        "wakes": len(wakes), "wake_ctx_mean": sum(e["ctx"] for e in wakes) / max(1, len(wakes)),
        "wake_kinds": dict(wake_kinds), "idle_wakes": len(idle_wakes), "idle_wake_w": sum(c["w"] for c in idle_wakes),
        "tools": dict(tools), "send_kinds": dict(send_kinds),
        "cold_wakes": len(cold), "cold_wake_w": sum(e["first"] for e in cold),
        "warm_wakes": len(warm), "warm_wake_w": sum(e["first"] for e in warm),
    }


def _pct(part, total):
    return f"{100 * part / total:5.1f}%"


def report(name, s):
    t = s["total_w"]
    print(f"\n== {name}: {s['sessions']} sessions, {s['calls']} calls, ${t:,.0f} (${t / max(1, s['sessions']):,.0f} per session)")
    for trig, b in sorted(s["episodes"].items(), key=lambda x: -x[1]["whole"]):
        print(f"  episodes {trig:8} {b['n']:5}   first call {_pct(b['first'], t)}   whole {_pct(b['whole'], t)}   calls/episode {b['calls'] / b['n']:.1f}")
    for kind, b in sorted(s["tool_turns"].items(), key=lambda x: -x[1]["w"]):
        print(f"  calls reading a {kind:11} result {b['n']:5}   {_pct(b['w'], t)}")
    print(f"  comms content in context: {_pct(sum(s['content'].values()), t)}  " + ", ".join(f"{k} {_pct(v, t).strip()}" for k, v in sorted(s["content"].items(), key=lambda x: -x[1])[:5]))
    print(f"  message wakes {s['wakes']}, mean context {s['wake_ctx_mean'] / 1e3:.0f}k tokens, read-and-stop {s['idle_wakes']} ({_pct(s['idle_wake_w'], t).strip()})")
    cold_mean = s["cold_wake_w"] / max(1, s["cold_wakes"])
    warm_mean = s["warm_wake_w"] / max(1, s["warm_wakes"])
    print(f"  cold-cache wakes {s['cold_wakes']} ({_pct(s['cold_wake_w'], t).strip()}, ${cold_mean:.2f} each), warm {s['warm_wakes']} ({_pct(s['warm_wake_w'], t).strip()}, ${warm_mean:.2f} each)")
    print(f"  wake kinds {sorted(s['wake_kinds'].items(), key=lambda x: -x[1])}")
    print(f"  tools {sorted(s['tools'].items(), key=lambda x: -x[1])[:14]}")
    print(f"  send kinds {sorted(s['send_kinds'].items(), key=lambda x: -x[1])[:8]}")


def _transcripts(root, since, until, exclude):
    """Transcripts under ROOT last written from the start of SINCE to the end of UNTIL (both YYYY-MM-DD,
    UNTIL optional), skipping paths that contain any EXCLUDE text. A session still running after UNTIL
    counts whole, so a window is only exact once its sessions are finished."""
    start = time.mktime(time.strptime(since, "%Y-%m-%d"))
    end = time.mktime(time.strptime(until, "%Y-%m-%d")) + 86400 if until else float("inf")
    return [p for p in glob.glob(os.path.join(root, "*", "*.jsonl"))
            if start <= os.path.getmtime(p) < end and not any(x in p for x in exclude)]


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--since", default="2026-12-08")
    parser.add_argument("--until", help="last day to include, YYYY-MM-DD (default: no end)")
    parser.add_argument("--root", default=os.path.expanduser("~/.claude/projects"))
    parser.add_argument("--exclude", action="append", default=[], help="skip transcripts whose path contains this")
    parser.add_argument("--role", choices=("pm", "worker"), help="report only this role")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    by_role = collections.defaultdict(list)
    for path in _transcripts(args.root, args.since, args.until, args.exclude):
        result = analyse(load(path))
        if len(result["calls"]) >= 5:
            by_role[result["role"]].append(result)
    roles = [args.role] if args.role else ["pm", "worker"]
    summary = {role: summarise(by_role[role]) for role in roles if role in by_role}
    if args.json:
        print(json.dumps(summary, indent=1, sort_keys=True))
        return
    for role in roles:
        if role in summary:
            report(role, summary[role])


if __name__ == "__main__":
    main()
