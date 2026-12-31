"""Delivery adapters: how a message envelope (messages.envelope) reaches the agent of each harness.

Every message waits in its recipient's inbox. An adapter says which channels its harness has to put
that message in front of the agent, and renders the envelope for each. Channels, best first:

  prompt  inject on the agent's next prompt (UserPromptSubmit `additionalContext`)
  start   inject at session start (SessionStart `additionalContext`)
  stop    block the agent's stop while urgent messages are unread (Stop `decision: block`)
  mcp     the agent reads its inbox with the devbox MCP server's msg_inbox tool
  cli     the agent runs devbox-msg inbox --unread
  type    devbox types a line into the agent's pane while it sits idle at its prompt

Typing never carries the message itself: it only wakes an idle agent, which then takes its messages
from the best pickup channel it has. docs/reference/hooks.md lists the channels each harness has at
the pinned versions; tests/repo/test_hooks_doc.py checks that table against ADAPTERS.

Runs in the agent hook and the nudge, on a remote target's helper too, so it must run on Python 3.10.
"""
from devbox.messaging import messages
from devbox.store import devbox_store as store

CHANNELS = ("prompt", "start", "stop", "mcp", "cli", "type")
CHANNEL_LABELS = {"prompt": "Inject on prompt", "start": "Inject at session start", "stop": "Block stop",
                  "mcp": "MCP tool", "cli": "CLI", "type": "Type into an idle pane"}
HOOK_CHANNELS = {"SessionStart": "start", "UserPromptSubmit": "prompt", "Stop": "stop"}
PICKUP = ("prompt", "mcp", "cli")  # where an agent woken by typing finds its messages, best first
WAKE_HINTS = {"prompt": "", "mcp": ": call the devbox msg_inbox tool", "cli": ": run devbox-msg inbox --unread"}
MAX_SENDERS = 3  # a wake line names this many senders, then `+N more`
STOP_REASON = "Unread urgent devbox messages arrived; handle them before stopping.\n"
CLI_ONLY = "cli-only"


class Adapter:
    """One harness: the channels it has, and the envelope rendered for each."""

    def __init__(self, name, channels, boundaries=()):
        self.name = name
        self.channels = frozenset(channels)
        self.boundaries = frozenset(boundaries)

    def best(self, offered=CHANNELS):
        """The first channel, in order of preference, that this harness has and OFFERED includes."""
        return next((c for c in CHANNELS if c in self.channels and c in offered), None)

    def hook_output(self, payload, envelopes, state=None, reminder=None):
        """(hook JSON, the envelopes it delivers) for the hook event in PAYLOAD; (None, []) when the event
        carries nothing. ENVELOPES are the unread ones for this pane. STATE is the structured-state text for a
        start or prompt (hook_context); REMINDER is the journal reminder for a Stop."""
        event = payload.get("hook_event_name")
        if HOOK_CHANNELS.get(event) not in self.channels:
            return None, []
        if event in ("SessionStart", "UserPromptSubmit"):
            return _injected(event, envelopes, state)
        # stop_hook_active means this Stop already follows one of our blocks.
        if payload.get("stop_hook_active"):
            return None, []
        return _stop_block([e for e in envelopes if e["urgency"] == "wake"], reminder)

    def boundary_output(self, boundary, envelopes, state=None, reminder=None):
        """(text, envelopes it delivers, hold) for a managed extension asking at BOUNDARY.

        A start or prompt boundary injects with the turn; a settle boundary asks to continue instead of
        going idle. The text is the same rendering the hooks use."""
        if boundary not in self.boundaries:
            return None, [], False
        if boundary in ("start", "prompt"):
            text = _injection_text(envelopes, state)
            return text, (envelopes if text else []), False
        urgent = [e for e in envelopes if e["urgency"] == "wake"]
        text = _stop_text(urgent, reminder)
        return text, (urgent if text else []), bool(text)


def _injection_text(envelopes, state):
    """ENVELOPES and STATE as the text injected into a start or prompt, or None when there is neither."""
    if not (envelopes or state):
        return None
    return "\n".join(([state] if state else []) + ([messages.context_text(envelopes)] if envelopes else []))


def _injected(event, envelopes, state):
    """ENVELOPES and STATE as the event's `additionalContext`, or nothing when there is neither."""
    text = _injection_text(envelopes, state)
    if text is None:
        return None, []
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}, envelopes


def _stop_text(urgent, reminder):
    """The Stop block's text for the URGENT envelopes and the journal REMINDER, or None when there is neither."""
    if not (urgent or reminder):
        return None
    text = (STOP_REASON + messages.context_text(urgent)) if urgent else ""
    text += ("\n" if text and reminder else "") + (reminder or "")
    return text


def _stop_block(urgent, reminder):
    """A Stop block for the URGENT envelopes and the journal REMINDER, or nothing when there is neither."""
    text = _stop_text(urgent, reminder)
    if text is None:
        return None, []
    return {"decision": "block", "reason": text}, urgent


HOOKS = ("prompt", "start", "stop")
BOUNDARIES = ("start", "prompt", "settle")
ADAPTERS = {
    "claude": Adapter("claude", HOOKS + ("mcp", "cli", "type")),
    "codex": Adapter("codex", HOOKS + ("mcp", "cli", "type")),
    "pi": Adapter("pi", HOOKS + ("cli", "type"), BOUNDARIES),
    CLI_ONLY: Adapter(CLI_ONLY, ("cli", "type")),
}


def for_agent(agent):
    """The adapter for a pane's AGENT: Claude, Codex and Pi by name, anything else (or no agent) CLI only."""
    return ADAPTERS.get(agent) or ADAPTERS[CLI_ONLY]


def for_entry(entry):
    """The adapter for one status agent ENTRY. A process-detected Pi may not have the
    managed extension loaded, so it can't inject on prompt; wake it through the CLI."""
    if isinstance(entry, dict):
        if entry.get("agent") == "pi" and entry.get("source") == "process":
            return ADAPTERS[CLI_ONLY]
        return for_agent(entry.get("agent"))
    return for_agent(entry)


def pickup(agents):
    """The best pickup channel every one of AGENTS (agent names or status entries on one pane) has;
    CLI when none is known."""
    adapters = [for_entry(a) for a in agents] or [ADAPTERS[CLI_ONLY]]
    return next((c for c in PICKUP if all(c in a.channels for a in adapters)), "cli")


def wake_line(envelopes, agents):
    """The line typed to wake an idle pane running AGENTS about ENVELOPES: how many, from whom and of what
    kind. When every agent on the pane has messages injected on the prompt it receives, that is all; else it
    says where to read them. Typed text arrives as the user's own prompt, so the line carries no body, only
    session names and kind words that passed validation."""
    count = len(envelopes)
    return "%d devbox message%s" % (count, "" if count == 1 else "s") + _from_part(envelopes) + WAKE_HINTS[pickup(agents)]


def _from_part(envelopes):
    """` from a, b +2 more (question, done)` for ENVELOPES, or nothing when no sender is a valid session name."""
    senders = _first_seen(e["from"]["session"] for e in envelopes if store.valid_name(e["from"]["session"]))
    if not senders:
        return ""
    shown = ", ".join(senders[:MAX_SENDERS]) + (" +%d more" % (len(senders) - MAX_SENDERS) if len(senders) > MAX_SENDERS else "")
    kinds = _first_seen(e["kind"] for e in envelopes if e["kind"] in messages.KINDS)
    return " from " + shown + (" (%s)" % ", ".join(kinds) if kinds else "")


def _first_seen(values):
    return list(dict.fromkeys(values))
