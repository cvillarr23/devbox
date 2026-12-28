"""Answer an agent's pending prompt by typing into its pane, only while it shows that prompt.

Runs where Zellij runs: in the server for local sessions, in the remote
helper for sessions on a target. Each answer goes through four steps:

1. Claim: the prompt record must have the id the user answered and no other
   answer may hold it (agent_state.claim_prompt).
2. Look: dump the pane's screen and check it with prompt_templates.resolve.
3. Type the keys that step resolved to. Look and type repeat for every step,
   so a dialog that moves on part way stops the answer instead of taking keys
   meant for something else.
4. Release: a delivered answer leaves the record `answering` for the next
   hook to remove (or removes it itself for a choice no hook reports); a
   refused one puts it back to `pending`.

The prompt record is not trusted to describe the screen: on a remote target
an agent can write any pane's record. The screen check is the guard, and a
mismatch anywhere types nothing more.

The whole sequence holds the session's typing lock, the one message nudges
take, so a nudge never lands between a digit and its Enter. While the user
holds the user-typing lease, nothing is typed and the result is busy.

Results: {"result": "delivered"}, {"result": "stale", "prompt": current or
None, "reason"}, {"result": "busy", "reason"} or {"result": "failed",
"reason"}; each also carries "prompt_type" when known.
"""
import time

from devbox.agents import agent_state
from devbox.store import devbox_store as store
from devbox.agents import pane_input
from devbox.agents import prompt_templates as templates

SETTLE = 0.3  # seconds after typing before the next look, for the screen to redraw
LOOK_TRIES = 6  # looks per step before a mismatch counts (the screen may still be redrawing)
LOOK_EVERY = 0.25


class Unreachable(RuntimeError):
    """The pane couldn't be focused, read or typed into."""


def pane_of(prompt_id):
    """The pane a prompt id ("<pane>-<seq>") belongs to."""
    pane, _, seq = str(prompt_id).rpartition("-")
    if not agent_state.PANE_RE.match(pane) or not seq.isdigit():
        raise ValueError("invalid prompt id: %r" % (prompt_id,))
    return pane


def answer(name, prompt_id, given, attach=None, sleep=time.sleep):
    """Deliver GIVEN (see prompt_templates.steps) to NAME's prompt PROMPT_ID."""
    if not isinstance(given, dict):
        raise ValueError("answer must be an object")
    pane = pane_of(prompt_id)
    with store.typing_lock(name):
        if store.typing_held(name):
            return {"result": "busy", "reason": "user typing"}
        state, record = agent_state.claim_prompt(name, pane, prompt_id)
        if state == "stale":
            return {"result": "stale", "prompt": record, "reason": "prompt changed"}
        kind = record.get("type")
        if state == "busy":
            return {"result": "busy", "reason": "answering", "prompt_type": kind}
        try:
            plan = templates.steps(record, given)
        except ValueError:
            agent_state.release_claim(name, pane, prompt_id)
            raise
        result = _deliver(name, pane, record, plan, attach, sleep)
        if result["result"] != "delivered":
            agent_state.release_claim(name, pane, prompt_id)
        else:
            choice = templates._choice(record.get("agent"), kind, given.get("choice"))
            if choice and choice.get("resolves_without_hook"):
                agent_state.clear_prompt(name, pane, prompt_id)  # no hook will report it (Claude's plain No)
        if result["result"] == "stale":
            result["prompt"] = agent_state.read_prompt(name, pane)
        return {**result, "prompt_type": kind}


def input_line(name, pane, text, attach=None, sleep=time.sleep):
    """Type TEXT as a new line into NAME's idle agent in PANE."""
    pane = str(pane)
    if not agent_state.PANE_RE.match(pane):
        raise ValueError("invalid pane id: %r" % (pane,))
    if not isinstance(text, str):
        raise ValueError("text must be a string")
    with store.typing_lock(name):
        if store.typing_held(name):
            return {"result": "busy", "reason": "user typing", "prompt_type": "input"}
        agents = [a for a in agent_state.session_status(name)["agents"] if a.get("pane") == pane]
        pending = agent_state.read_prompt(name, pane)
        if not agents or pending or any(a.get("state") not in ("idle", "done") for a in agents):
            return {"result": "stale", "prompt": pending, "reason": "agent is not idle", "prompt_type": "input"}
        record = {"agent": agents[0].get("agent"), "type": "input"}
        result = _deliver(name, pane, record, templates.steps(record, {"text": text}), attach, sleep)
        return {**result, "prompt_type": "input"}


def _deliver(name, pane, record, plan, attach, sleep):
    prompt_id = record.get("id")
    try:
        with (attach or pane_input.attached)(name) as pane_io:
            dialog = None  # the last step that named the dialog on screen
            for i, step in enumerate(plan):
                if i and prompt_id and not agent_state.renew_claim(name, pane, prompt_id):
                    return {"result": "stale", "reason": "prompt resolved during the answer"}
                if "expect" in step or "expect_text" in step:
                    dialog = step
                keys = _look(pane_io, pane, record, step, dialog, sleep)
                if keys:
                    if not pane_io.press(pane, keys):
                        raise Unreachable("could not type into pane %s" % pane)
                    sleep(SETTLE)
    except templates.Mismatch as exc:
        return {"result": "stale", "reason": str(exc)}
    except Unreachable as exc:
        return {"result": "failed", "reason": str(exc)}
    return {"result": "delivered"}


def _still_shown(record, dialog, screen):
    """Text and named keys don't look at the screen themselves: before typing them, the
    dialog the answer started on must still be there (for idle input: still no dialog)."""
    agent = record.get("agent")
    if record.get("type") == "input":
        if any(templates.signature_matches(agent, kind, screen) for kind in templates.SIGNATURES.get(agent, {})):
            raise templates.Mismatch("a dialog opened")
    elif dialog is None:
        raise templates.Mismatch("no dialog checked before typing")
    else:
        templates.resolve(record, dialog, screen)


def _look(pane_io, pane, record, step, dialog, sleep):
    """The keys for STEP on the pane's current screen. A mismatch is looked at again
    a few times, since the last keys may still be redrawing it; nothing is typed
    until a look matches."""
    for attempt in range(LOOK_TRIES):
        screen = pane_io.dump(pane)
        if screen is None:
            raise Unreachable("could not read pane %s" % pane)
        try:
            if "text" in step or "key" in step:
                _still_shown(record, dialog, screen)
            return templates.resolve(record, step, screen)
        except templates.Mismatch:
            if attempt == LOOK_TRIES - 1:
                raise
            sleep(LOOK_EVERY)
