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
mismatch anywhere types nothing more. A dialog too tall for its pane is scrolled
up to check all of it, then back down, before anything is typed. An option that a
short pane hides is brought into view by moving the cursor, and read before its
digit is typed.

The whole sequence holds the session's typing lock, the one message nudges
take, so a nudge never lands between a digit and its Enter. While the user
holds the user-typing lease, nothing is typed and the result is busy.

Results: {"result": "delivered"}, {"result": "stale", "prompt": current or
None, "reason"}, {"result": "busy", "reason"} or {"result": "failed",
"reason"}; each also carries "prompt_type" when known. A stale or failed delivery
has "typed": what already went into the dialog, in words, [] for nothing, and "size":
the pane's [columns, rows], or None. Every result but delivered has "code", one of
prompt_templates.CODES, which unlike "reason" never quotes the dialog.
"""
import time

from devbox.agents import agent_state
from devbox.store import devbox_store as store
from devbox.agents import pane_input
from devbox.agents import prompt_templates as templates

SETTLE = 0.3  # seconds after typing before the next look, for the screen to redraw
LOOK_TRIES = 6  # looks per step before a mismatch counts (the screen may still be redrawing)
LOOK_EVERY = 0.25
SCROLL_LOOKS = 10  # quick looks at a scrolling screen: a tall dialog is scrolled for every step of its answer
SCROLL_EVERY = 0.05
MAX_SCROLLS = 12  # Page Ups to reach the top of a dialog that is taller than its pane
MAX_MOVES = 12  # Downs, and as many Ups, to reach an option: a question has at most 4, a text field and a Submit row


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
            return {"result": "busy", "reason": "user typing", "code": "busy"}
        state, record = agent_state.claim_prompt(name, pane, prompt_id)
        if state == "stale":
            return {"result": "stale", "prompt": record, "reason": "prompt changed", "code": "prompt-changed"}
        kind = record.get("type")
        if state == "busy":
            return {"result": "busy", "reason": "answering", "code": "busy", "prompt_type": kind}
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
            return {"result": "busy", "reason": "user typing", "code": "busy", "prompt_type": "input"}
        agents = [a for a in agent_state.session_status(name)["agents"] if a.get("pane") == pane]
        pending = agent_state.read_prompt(name, pane)
        if not agents or pending or any(a.get("state") not in ("idle", "done") for a in agents):
            return {"result": "stale", "prompt": pending, "reason": "agent is not idle", "code": "not-idle",
                    "prompt_type": "input"}
        record = {"agent": agents[0].get("agent"), "type": "input"}
        result = _deliver(name, pane, record, templates.steps(record, {"text": text}), attach, sleep)
        return {**result, "prompt_type": "input"}


def _deliver(name, pane, record, plan, attach, sleep):
    typed = []
    try:
        with (attach or pane_input.attached)(name) as pane_io:
            try:
                _type_steps(pane_io, name, pane, record, plan, typed, sleep)
            except (templates.Mismatch, Unreachable) as exc:
                return {**_refusal(exc), "typed": typed, "size": pane_io.size(pane)}
    except Unreachable as exc:
        return {**_refusal(exc), "typed": typed, "size": None}
    return {"result": "delivered"}


def _refusal(exc):
    if isinstance(exc, templates.Mismatch):
        return {"result": "stale", "reason": str(exc), "code": exc.code}
    return {"result": "failed", "reason": str(exc), "code": "unreachable"}


def _type_steps(pane_io, name, pane, record, plan, typed, sleep):
    """Look and type for each step of PLAN, adding to TYPED what went in."""
    def renew():
        if record.get("id") and not agent_state.renew_claim(name, pane, record["id"]):
            raise templates.Mismatch("prompt resolved during the answer", "claim-lost")

    dialog = None  # the last step that named the dialog on screen
    for i, step in enumerate(plan):
        if i:
            renew()
        if "expect" in step or "expect_text" in step:
            dialog = step
        keys = _look(pane_io, pane, record, step, dialog, renew, sleep)
        if keys:
            typed += _in_words(step, dialog)
            if not pane_io.press(pane, keys):
                raise Unreachable("could not type into pane %s" % pane)
            sleep(SETTLE)


def _in_words(step, dialog):
    """What STEP types, for the user, as a list of one or none: a bare Enter or Tab only confirms what is listed."""
    said = step.get("text") or step.get("digit") or step.get("box") or step.get("move_to")
    if not said:
        return []
    said = said if isinstance(said, str) else said[0]
    header = (dialog or {}).get("header")
    return ["%s: %s" % (header, said) if header else said]


def _still_shown(record, dialog, screen):
    """Text and named keys don't look at the screen themselves: before typing them, the
    dialog the answer started on must still be there (for idle input: still no dialog)."""
    agent = record.get("agent")
    if record.get("type") == "input":
        if any(templates.signature_matches(agent, kind, screen) for kind in templates.SIGNATURES.get(agent, {})):
            raise templates.Mismatch("a dialog opened", "dialog")
    elif dialog is None:
        raise templates.Mismatch("no dialog checked before typing", "dialog")
    else:
        templates.resolve(record, dialog, screen)


def _look(pane_io, pane, record, step, dialog, renew, sleep):
    """The keys for STEP on the pane's current screen. A mismatch is looked at again
    a few times, since the last keys may still be redrawing it; nothing is typed
    until a look matches."""
    checked = dialog if _needs_dialog(step) else step
    last = None
    for attempt in range(LOOK_TRIES):
        screen = _dump(pane_io, pane)
        try:
            return _keys_for(record, step, dialog, screen)
        except templates.Mismatch as exc:
            if screen == last and exc.code in ("option", "text-row") and templates.can_move(record, dialog, screen):
                return _bring_into_view(pane_io, pane, record, step, dialog, screen, renew, sleep)
            if screen == last and checked and templates.can_scroll(record, checked, screen):
                return _keys_for(record, step, dialog, _scrolled(pane_io, pane, screen, sleep))
            if attempt == LOOK_TRIES - 1:
                raise
            last = screen
            sleep(LOOK_EVERY)


def _dump(pane_io, pane):
    screen = pane_io.dump(pane)
    if screen is None:
        raise Unreachable("could not read pane %s" % pane)
    return screen


def _needs_dialog(step):
    """Whether STEP's keys go to whatever is open, so the dialog has to be checked again."""
    return "text" in step or "key" in step or "submit" in step


def _keys_for(record, step, dialog, screen):
    if _needs_dialog(step):
        _still_shown(record, dialog, screen)
    return templates.resolve(record, step, screen, dialog)


def _bring_into_view(pane_io, pane, record, step, dialog, screen, renew, sleep):
    """The keys for STEP once moving the cursor, one way and then the other, has shown its row. The dialog is
    checked before every move and once more before STEP's own keys. Two moves that change nothing mean the
    end was reached; one doesn't, as Claude 2.1.358's plan dialog ignores the first Up after a Down on its last row."""
    missing = None
    for key in templates.move_order(record, dialog, step, screen):
        still = 0
        for _ in range(MAX_MOVES):
            renew()
            before, screen = screen, _scroll(pane_io, pane, key, screen, sleep)
            if not templates.can_move(record, dialog, screen):
                raise templates.Mismatch("the dialog changed while it was read", "changed")
            try:
                return _keys_for(record, step, dialog, screen)
            except templates.Mismatch as exc:
                missing = exc
            still = still + 1 if screen == before else 0
            if still == 2:
                break
    raise missing


def _scrolled(pane_io, pane, screen, sleep):
    """SCREEN with the part of its dialog that is cut off above it, read by scrolling up. The
    dialog is scrolled back down before this returns or raises."""
    whole = view = screen
    try:
        for _ in range(MAX_SCROLLS):
            if templates.whole_dialog(whole):
                return whole
            before, view = view, _scroll(pane_io, pane, "PAGE_UP", view, sleep)
            if view == before:
                break
            whole = templates.join_scrolled(view, whole)
        raise templates.Mismatch("the terminal is too short to show the whole dialog", "too-short")
    finally:
        _scroll_back(pane_io, pane, view, screen, sleep)


def _scroll(pane_io, pane, key, before, sleep):
    """Press KEY and return the screen once it differs from BEFORE and has stopped changing, or
    what it shows after the last look."""
    if not pane_io.press(pane, [key]):
        raise Unreachable("could not scroll pane %s" % pane)
    last = before
    for _ in range(SCROLL_LOOKS):
        sleep(SCROLL_EVERY)
        now = _dump(pane_io, pane)
        if now == last != before:
            break
        last = now
    return last


def _scroll_back(pane_io, pane, view, screen, sleep):
    """From VIEW back to SCREEN; Mismatch when the pane shows anything else, as the dialog may have changed meanwhile."""
    _scroll(pane_io, pane, "CTRL_END", view, sleep)
    for _ in range(LOOK_TRIES):
        if _dump(pane_io, pane) == screen:
            return
        sleep(LOOK_EVERY)
    raise templates.Mismatch("the dialog changed while it was read", "changed")
