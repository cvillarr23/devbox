"""Answering a pending prompt as the user: claim, look, type, release, and who may ask for it.

A fake terminal stands in for Zellij: its screen moves on as keys arrive, and
it records every key, so each refusal can show that nothing was typed.
"""
import asyncio
import contextlib
import json
import os
import sys
import threading
import time
from pathlib import Path
from unittest.mock import AsyncMock

import aiohttp
import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.agents import agent_state  # noqa: E402
from devbox.store import devbox_store as store  # noqa: E402
from devbox.store import events  # noqa: E402
from devbox.cli import mcp_server  # noqa: E402
from devbox.messaging import messages  # noqa: E402
from devbox.agents import pane_input  # noqa: E402
from devbox.agents import prompt_answer  # noqa: E402
from devbox.install import release  # noqa: E402
from devbox.remote import remote  # noqa: E402
from devbox.runtime import runtime  # noqa: E402
from devbox.gateway import server  # noqa: E402

SCREENS = Path(__file__).resolve().parents[2] / "fixtures" / "hooks" / "claude-2.1.358" / "screens"
ME = os.getpid()


def screen(name):
    return (SCREENS / ("claude-%s.txt" % name)).read_text()


class FakeTerm:
    """One agent pane. MOVES maps (screen, key) to the screen shown after that key."""

    def __init__(self, current, moves=None, log=None, on_press=None):
        self.current, self.moves, self.on_press = current, moves or {}, on_press
        self.keys = [] if log is None else log
        self.dumps = 0

    def dump(self, pane):
        self.dumps += 1
        return screen(self.current) if self.current else None

    def size(self, pane):
        return [45, 12]

    def press(self, pane, keys):
        for key in keys:
            self.keys.append(key)
            if self.on_press:
                self.on_press(key)
            self.current = self.moves.get((self.current, key), self.current)
        return True

    def attach(self, session):
        return contextlib.nullcontext(self)


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("DEVBOX_STATE_DIR", str(tmp_path))
    (tmp_path / "sessions/s1").mkdir(parents=True)  # as the gateway does at session start; hooks never make it
    monkeypatch.setattr(prompt_answer, "SETTLE", 0)
    monkeypatch.setattr(prompt_answer, "LOOK_EVERY", 0)
    return tmp_path


def permission(name="s1", pane="0"):
    return agent_state.write_prompt(name, pane, "claude", "permission",
                              permission={"tool": "Bash", "summary": "Create probe-file.txt",
                                          "input": {"command": "touch probe-file.txt"}})


def idle_agent(name="s1", pane="0"):
    agent_state.record_agent_event(name, pane, "claude", {"hook_event_name": "Stop", "session_id": "x"}, ME)


def answer(term, prompt_id, given, name="s1"):
    return prompt_answer.answer(name, prompt_id, given, attach=term.attach, sleep=lambda s: None)


# --- claim, look, type -------------------------------------------------------

def test_permission_is_answered_with_the_digit_on_screen_and_left_for_the_hook():
    record = permission()
    term = FakeTerm("permission-bash")
    assert answer(term, record["id"], {"choice": "yes"}) == {"result": "delivered", "prompt_type": "permission"}
    assert term.keys == ["1"]
    after = agent_state.read_prompt("s1", "0")
    assert after["id"] == record["id"] and after["status"] == "answering"


def test_plain_no_clears_the_record_itself():
    record = permission()
    term = FakeTerm("permission-bash")
    assert answer(term, record["id"], {"choice": "no"})["result"] == "delivered"
    assert term.keys == ["4"] and agent_state.read_prompt("s1", "0") is None


def test_stale_id_is_refused_without_typing():
    old = permission()
    agent_state.clear_prompt("s1", "0")
    current = permission()  # answered in the terminal; a new dialog came up
    term = FakeTerm("permission-bash")
    result = answer(term, old["id"], {"choice": "yes"})
    assert result["result"] == "stale" and result["prompt"]["id"] == current["id"]
    assert term.keys == [] and term.dumps == 0


def test_missing_prompt_is_stale_with_no_prompt():
    term = FakeTerm("permission-bash")
    assert answer(term, "0-4", {"choice": "yes"}) == {"result": "stale", "prompt": None, "reason": "prompt changed",
                                                      "code": "prompt-changed"}
    assert term.keys == []


def test_mismatched_screen_is_refused_without_typing_and_the_claim_released():
    record = permission()
    term = FakeTerm("plan")  # the record says permission, the pane shows a plan dialog
    result = answer(term, record["id"], {"choice": "yes"})
    assert result["result"] == "stale" and result["prompt"]["status"] == "pending"
    assert term.keys == []


def test_a_dialog_that_moves_on_part_way_gets_nothing_more():
    """Plan feedback is a digit, the text, then Enter; the screen is checked before each."""
    record = agent_state.write_prompt("s1", "0", "claude", "plan", plan={"text": "…"})
    term = FakeTerm("plan", moves={("plan", "3"): "idle"})  # the agent went on after the digit
    result = answer(term, record["id"], {"choice": "feedback", "text": "use cat"})
    assert result["result"] == "stale" and term.keys == ["3"]


def test_plan_feedback_types_digit_text_and_enter():
    record = agent_state.write_prompt("s1", "0", "claude", "plan", plan={"text": "…"})
    term = FakeTerm("plan", moves={("plan", "3"): "plan-feedback"})
    assert answer(term, record["id"], {"choice": "feedback", "text": "use cat"})["result"] == "delivered"
    assert term.keys == ["3", "use cat", "ENTER"]


def test_multi_question_walks_the_tabs_and_submits_after_the_review():
    request = next(json.loads(line) for line in (SCREENS.parent / "question-multi.jsonl").read_text().splitlines()
                   if json.loads(line)["hook_event_name"] == "PermissionRequest")
    record = agent_state.write_prompt("s1", "0", "claude", "question", question={"questions": request["tool_input"]["questions"]})
    term = FakeTerm("question-multi-tab1", moves={
        ("question-multi-tab1", "1"): "question-multi-tab1-checked",
        ("question-multi-tab1-checked", "TAB"): "question-multi-tab2",
        ("question-multi-tab2", "ENTER"): "question-multi-review",
        ("question-multi-review", "1"): "idle"})
    given = {"answers": {"Which fruits should the probe pack?": ["Apple", "Cherry"], "What size box?": {"text": "medium"}}}
    assert answer(term, record["id"], given)["result"] == "delivered"
    assert term.keys == ["1", "3", "TAB", "3", "medium", "ENTER", "1"]


class Walk(FakeTerm):
    """Replays a recorded dialog: each key must be the one that was pressed next, and shows the screen recorded after it."""

    def __init__(self, name):
        super().__init__(None)
        parts = (WALKS / (name + ".txt")).read_text().split("=== ")[1:]
        self.frames = [part.split("\n", 1) for part in parts]
        self.at = 0

    def dump(self, pane):
        return self.frames[self.at][1]

    def press(self, pane, keys):
        for key in keys:
            self.keys.append(key)
            self.at += 1
            assert self.frames[self.at][0] == key
        return True

    @property
    def typed(self):
        return [k for k in self.keys if k not in ("PAGE_UP", "CTRL_END")]


WALKS = SCREENS.parent / "walks"
LONG = "a much longer answer that goes over several lines on a phone so that the review does not fit"


def asked(name, first=""):
    """(record, answers) of a recorded walk. FIRST goes before the first question's text."""
    questions = json.loads((WALKS / "questions.json").read_text())[name]
    questions[0]["question"] = first + questions[0]["question"]
    picks = [[o["label"] for o in q["options"][:2]] if q["multiSelect"] else {"text": LONG} if i % 2
             else q["options"][1]["label"] for i, q in enumerate(questions)]
    record = agent_state.write_prompt("s1", "0", "claude", "question", question={"questions": questions})
    return record, {"answers": {q["question"]: pick for q, pick in zip(questions, picks)}}


@pytest.mark.parametrize("size", ["160x50", "48x40", "48x22", "48x16"])
def test_four_wrapped_questions_are_answered_from_start_to_review(size):
    term = Walk("question-four-" + size)
    record, given = asked("four")
    assert answer(term, record["id"], given)["result"] == "delivered"
    assert term.typed == ["2", "3", LONG, "ENTER", "1", "2", "TAB", "3", LONG, "ENTER", "1"]
    assert term.at == len(term.frames) - 1
    assert ("PAGE_UP" in term.keys) == (size == "48x16")


def test_a_question_cut_off_at_the_top_is_read_by_scrolling():
    term = Walk("question-paragraphs-48x14")
    record, given = asked("paragraphs")
    assert answer(term, record["id"], given)["result"] == "delivered"
    assert term.typed == ["2"] and term.keys[-2:] == ["CTRL_END", "2"]


@pytest.mark.parametrize("name, size", [("four", "48x16"), ("paragraphs", "48x14")])
def test_a_cut_off_question_with_another_beginning_is_refused_and_scrolled_back(name, size):
    term = Walk("question-%s-%s" % (name, size))
    record, given = asked(name, first="Unlike before: ")
    result = answer(term, record["id"], given)
    assert (result["result"], result["typed"], term.typed) == ("stale", [], [])
    assert term.keys[-1] == "CTRL_END"


def test_a_cut_off_dialog_that_changes_while_it_is_read_gets_nothing():
    term = Walk("question-paragraphs-48x14")
    term.frames[[key for key, _ in term.frames].index("CTRL_END")][1] = screen("idle")
    record, given = asked("paragraphs")
    result = answer(term, record["id"], given)
    assert (result["result"], term.typed) == ("stale", [])


def test_a_cut_off_dialog_that_cannot_scroll_is_refused():
    term = Walk("question-paragraphs-48x14")
    term.press = lambda pane, keys: term.keys.extend(keys) or True
    record, given = asked("paragraphs")
    result = answer(term, record["id"], given)
    assert (result["result"], term.keys) == ("stale", ["PAGE_UP", "CTRL_END"])


def test_an_answer_that_stops_part_way_says_what_was_typed():
    term = Walk("question-four-48x40")
    tab3 = [key for key, _ in term.frames].index("ENTER")
    term.frames[tab3][1] = screen("idle")
    record, given = asked("four")
    result = answer(term, record["id"], given)
    assert result["result"] == "stale" and result["typed"] == [
        "Zellij test: Make it step 1 of the plan", "Last viewer: Type something", "Last viewer: " + LONG]


# --- options hidden by a short terminal ---------------------------------------

SHORT = "a longer answer that goes over some lines on a phone"
MOVES = ("UP", "DOWN", "PAGE_UP", "CTRL_END")


def short(name):
    """(term, record, answer) of a recorded walk "<questions>-<pick>-<size>": the last option, or free text;
    a multi-select always takes its first and last option."""
    questions, pick = name.split("-")[:2]
    asked_now = json.loads((WALKS / "short-questions.json").read_text())[questions]
    record = agent_state.write_prompt("s1", "0", "claude", "question", question={"questions": asked_now})
    picks = {q["question"]: _short_pick([o["label"] for o in q["options"]], q["multiSelect"], pick) for q in asked_now}
    return Walk("short-" + name), record, {"answers": picks}


def _short_pick(labels, multi, pick):
    if multi:
        return [labels[0], labels[-1]]
    return {"text": SHORT} if pick == "text" else labels[-1]


@pytest.mark.parametrize("name, typed", [
    ("single-last-45x12", ["4"]),
    ("single-last-45x16", ["4"]),
    ("single-text-45x12", [SHORT, "ENTER"]),
    ("single-text-45x16", [SHORT, "ENTER"]),
    ("single-last-45x16-from-text-row", ["4"]),
    ("multi-last-45x12", ["1", "4", "TAB", "ENTER"]),
    ("multi-last-45x16", ["1", "4", "TAB", "ENTER"]),
    ("multi-last-60x40", ["1", "4", "TAB", "ENTER"]),
    ("multi-last-60x40-ticked", ["1", "2", "4", "TAB", "ENTER"]),
    ("four-last-48x22", ["4", "1", "4", "TAB", "2", "2", "1"]),
    ("four-text-48x22", [SHORT, "ENTER", "1", "4", "TAB", "3", SHORT, "ENTER", "3", SHORT, "ENTER", "1"]),
])
def test_a_question_is_answered_when_a_short_terminal_hides_options(name, typed):
    term, record, given = short(name)
    assert answer(term, record["id"], given)["result"] == "delivered"
    assert [k for k in term.keys if k not in MOVES] == typed
    assert term.at == len(term.frames) - 1


@pytest.mark.parametrize("name, kind, given, typed", [
    ("perm-no-45x8", "permission", {"choice": "no"}, ["4"]),
    ("plan-feedback-45x12", "plan", {"choice": "feedback", "text": SHORT}, [SHORT, "ENTER"]),
    ("plan-yes_auto-45x12-from-text-row", "plan", {"choice": "yes_auto"}, ["1"]),
])
def test_a_permission_or_plan_is_answered_when_only_one_choice_shows(name, kind, given, typed):
    record = agent_state.write_prompt("s1", "0", "claude", kind, **{kind: {"text": "…"}})
    term = Walk("short-" + name)
    assert answer(term, record["id"], given)["result"] == "delivered"
    assert [k for k in term.keys if k not in MOVES] == typed


def test_a_dialog_that_changes_while_the_cursor_moves_gets_nothing_more():
    term, record, given = short("single-last-45x16")
    term.frames[2][1] = screen("permission-bash")
    result = answer(term, record["id"], given)
    assert (result["result"], result["code"], result["typed"], term.keys) == ("stale", "changed", [], ["DOWN", "DOWN"])


def test_another_option_beside_the_number_is_refused():
    """The row that comes into view is read; its number isn't taken from the option's place in the list."""
    term, record, given = short("single-last-45x16")
    term.frames = [[key, shown.replace("Hand held", "Tied to a drone")] for key, shown in term.frames]
    result = answer(term, record["id"], given)
    assert result["result"] == "stale" and result["typed"] == [] and "4" not in term.keys


def test_moves_stop_when_the_wanted_option_never_shows():
    term, record, given = short("single-last-45x16")
    term.press = lambda pane, keys: term.keys.extend(keys) or True
    result = answer(term, record["id"], given)
    assert (result["code"], result["size"], result["typed"]) == ("option", [45, 12], [])
    assert term.keys == ["DOWN", "DOWN", "UP", "UP"]


def test_a_box_ticked_wrongly_stops_a_lone_multi_select_before_it_is_sent():
    """There is no review screen to catch it."""
    term, record, given = short("multi-last-60x40")
    term.frames[2][1] = term.frames[2][1].replace("4. [✔]", "4. [ ]")
    result = answer(term, record["id"], given)
    assert (result["result"], result["code"], term.keys) == ("stale", "box", ["1", "4"])


@pytest.mark.parametrize("result, line", [
    ({"result": "stale", "reason": "'Secret plan' is not on screen", "prompt_type": "question", "code": "option",
      "size": [45, 12]}, "Answer refused in s1: type=question code=option size=45x12"),
    ({"result": "stale", "reason": "Secret", "prompt_type": "Secret", "code": "Secret", "size": ["Secret", 1]},
     "Answer refused in s1: type=unknown code=unknown size=unknown"),
    ({"result": "failed", "code": ["Secret"], "size": "Secret"},
     "Answer refused in s1: type=unknown code=unknown size=unknown"),
    ({"result": "busy", "code": "busy"}, None),
    ({"result": "delivered"}, None),
])
def test_a_refused_answer_is_logged_without_any_text_of_the_dialog(monkeypatch, capsys, result, line):
    rt = runtime.Runtime()
    rt.sessions["s1"] = {"target": {"type": "local"}}
    monkeypatch.setattr(prompt_answer, "answer", lambda *args: result)
    assert asyncio.run(rt.user_action("s1", "answer", {"prompt_id": "0-1", "answer": {}})) == result
    assert capsys.readouterr().out.splitlines() == ([line] if line else [])


def test_the_pane_size_is_read_from_zellij(monkeypatch):
    panes = [{"id": 0, "is_plugin": True, "pane_content_columns": 1, "pane_content_rows": 1},
             {"id": 0, "is_plugin": False, "pane_content_columns": 45, "pane_content_rows": 12}]
    listed = {"text": json.dumps(panes)}
    monkeypatch.setattr(pane_input, "_action", lambda session, *args: listed["text"])
    assert pane_input._Pane("s1").size("0") == [45, 12]
    assert pane_input._Pane("s1").size("7") is None
    for listed["text"] in (None, "not json", '[{"id": 0}]'):
        assert pane_input._Pane("s1").size("0") is None


def test_a_redrawing_screen_is_looked_at_again_before_refusing():
    record = permission()
    term = FakeTerm(None)
    frames = iter(["idle", "permission-bash"])

    def dump(pane):
        term.current = next(frames, "permission-bash")
        return screen(term.current)
    term.dump = dump
    assert answer(term, record["id"], {"choice": "yes"})["result"] == "delivered"


def test_unreadable_pane_fails_without_typing():
    record = permission()
    term = FakeTerm(None)
    assert answer(term, record["id"], {"choice": "yes"})["result"] == "failed"
    assert term.keys == [] and agent_state.read_prompt("s1", "0")["status"] == "pending"


def test_bad_answer_is_rejected_and_leaves_the_prompt_pending():
    record = permission()
    with pytest.raises(ValueError):
        answer(FakeTerm("permission-bash"), record["id"], {"choice": "launch"})
    assert agent_state.read_prompt("s1", "0")["status"] == "pending"


def test_second_concurrent_answer_is_busy_and_types_nothing():
    """Two tabs answer the same prompt at once: one types, the other is refused."""
    record = permission()
    inside, release_first = threading.Event(), threading.Event()

    def hold(key):
        inside.set()
        release_first.wait(5)
    first = FakeTerm("permission-bash", on_press=hold)
    results = {}
    worker = threading.Thread(target=lambda: results.setdefault("first", answer(first, record["id"], {"choice": "yes"})))
    worker.start()
    assert inside.wait(5)
    second = FakeTerm("permission-bash")
    late = threading.Thread(target=lambda: results.setdefault("second", answer(second, record["id"], {"choice": "no"})))
    late.start()
    time.sleep(0.2)
    release_first.set()
    worker.join(5)
    late.join(5)
    assert results["first"]["result"] == "delivered"
    assert results["second"]["result"] == "busy" and second.keys == []


def test_claim_lease_lapses_back_to_pending():
    record = permission()
    state, _ = agent_state.claim_prompt("s1", "0", record["id"], lease=-1)
    assert state == "claimed"
    assert agent_state.read_prompt("s1", "0")["status"] == "pending"
    assert agent_state.claim_prompt("s1", "0", record["id"])[0] == "claimed"
    assert agent_state.claim_prompt("s1", "0", record["id"])[0] == "busy"


def test_nudge_never_lands_between_a_digit_and_its_enter(monkeypatch):
    """Answer and nudge type under the same lock: the nudge's line comes after the whole answer."""
    record = agent_state.write_prompt("s1", "0", "claude", "plan", plan={"text": "…"})
    log, started = [], threading.Event()

    def slow(key):
        started.set()
        time.sleep(0.15)
    term = FakeTerm("plan", moves={("plan", "3"): "plan-feedback"}, log=log, on_press=slow)
    nudge_term = FakeTerm("idle", log=log)
    monkeypatch.setattr(pane_input, "attached", nudge_term.attach)
    monkeypatch.setattr(pane_input.time, "sleep", lambda s: None)
    worker = threading.Thread(target=answer, args=(term, record["id"], {"choice": "feedback", "text": "use cat"}))
    worker.start()
    assert started.wait(5)
    assert pane_input.type_line("s1", "0", "1 devbox message: run devbox-msg inbox --unread") is True
    worker.join(5)
    assert log == ["3", "use cat", "ENTER", "1 devbox message: run devbox-msg inbox --unread", "ENTER"]


# --- user-typing lease -------------------------------------------------------

def test_typing_lease_has_any_number_of_holders_each_releasing_its_own():
    lease = store.take_typing("s1", "tab-a")
    assert lease["holder"] == "tab-a" and lease["until"] > time.time()
    assert store.take_typing("s1", "tab-b")["holder"] == "tab-b"  # another tab is never refused
    assert store.typing_holders("s1") == ["tab-a", "tab-b"]
    assert store.release_typing("s1", "tab-c") is False
    assert store.release_typing("s1", "tab-a") is True and store.typing_held("s1")["holder"] == "tab-b"
    assert store.release_typing("s1", "tab-b") is True and store.typing_held("s1") is None
    assert not os.path.exists(store._typing_path("s1"))


def test_typing_lease_lapses_per_holder_after_its_ttl():
    store.take_typing("s1", "tab-a", ttl=-1)
    assert store.typing_held("s1") is None and store.typing_holders("s1") == []
    store.take_typing("s1", "tab-a", ttl=store.TYPING_LEASE)
    store.take_typing("s1", "tab-b", ttl=-1)
    assert store.typing_holders("s1") == ["tab-a"]
    renewed = store.take_typing("s1", "tab-a", ttl=60)  # a renewal pushes the end out
    assert store.typing_held("s1") == renewed


def test_typing_held_is_the_longest_lived_holder():
    store.take_typing("s1", "tab-a", ttl=5)
    store.take_typing("s1", "tab-b", ttl=10)
    assert store.typing_held("s1")["holder"] == "tab-b"


def test_typing_lease_reads_the_older_single_holder_file():
    store._ensure_dir("s1")
    store._atomic_write(store._typing_path("s1"), json.dumps({"holder": "tab-a", "until": time.time() + 10}))
    assert store.typing_holders("s1") == ["tab-a"]
    store.take_typing("s1", "tab-b")
    assert store.typing_holders("s1") == ["tab-a", "tab-b"]


def test_typing_lease_rejects_a_bad_holder():
    for bad in ("", None, "x" * 129):
        with pytest.raises(ValueError):
            store.take_typing("s1", bad)


def test_answer_and_nudge_wait_while_the_user_types(monkeypatch):
    record = permission()
    store.take_typing("s1", "tab-a")
    term = FakeTerm("permission-bash")
    assert answer(term, record["id"], {"choice": "yes"}) == {"result": "busy", "reason": "user typing", "code": "busy"}
    assert term.keys == [] and agent_state.read_prompt("s1", "0")["status"] == "pending"
    monkeypatch.setattr(pane_input, "attached", term.attach)
    assert pane_input.type_line("s1", "0", "hi") is False and term.keys == []
    messages.deliver("s1", {"session": "pm", "pane": None}, None, "blocker", "look", urgent=True)
    assert messages.nudge_due("s1", lambda: pytest.fail("not asked while the user types"),
                              now=time.time() + 3600) == []


# --- idle input ----------------------------------------------------------------

def test_input_goes_only_to_an_idle_agent_showing_its_empty_box():
    idle_agent()
    term = FakeTerm("idle")
    result = prompt_answer.input_line("s1", "0", "carry on\nplease", attach=term.attach, sleep=lambda s: None)
    assert result == {"result": "delivered", "prompt_type": "input"}
    assert term.keys == ["carry on please", "ENTER"]


def test_input_waits_while_a_suggestion_is_prefilled_in_the_box():
    idle_agent()
    term = FakeTerm("idle-suggestion")
    result = prompt_answer.input_line("s1", "0", "carry on", attach=term.attach, sleep=lambda s: None)
    assert result["result"] == "stale" and term.keys == []


def test_input_is_refused_when_a_dialog_shows_or_the_agent_is_busy():
    idle_agent()
    term = FakeTerm("permission-bash")  # idle by the hooks, but a dialog is up
    assert prompt_answer.input_line("s1", "0", "hi", attach=term.attach, sleep=lambda s: None)["result"] == "stale"
    agent_state.record_agent_event("s1", "0", "claude", {"hook_event_name": "UserPromptSubmit", "session_id": "x"}, ME)
    assert prompt_answer.input_line("s1", "0", "hi", attach=term.attach, sleep=lambda s: None)["result"] == "stale"
    assert term.keys == []


# --- remote helper -------------------------------------------------------------

def test_forged_record_on_a_remote_target_is_never_typed_into(monkeypatch):
    """On a target an agent can write any pane's record; with no matching dialog on screen
    the helper's answer types nothing."""
    idle_agent()
    forged = agent_state.write_prompt("s1", "0", "claude", "permission", permission={"tool": "Bash"})
    term = FakeTerm("idle")
    monkeypatch.setattr(pane_input, "attached", term.attach)
    monkeypatch.setattr(prompt_answer.time, "sleep", lambda s: None)
    result = remote.rpc({"operation": "answer", "session": "s1", "prompt_id": forged["id"],
                         "answer": {"choice": "yes"}})
    assert result["result"] == "stale" and term.keys == []


def test_helper_answers_over_rpc(monkeypatch):
    record = permission()
    term = FakeTerm("permission-bash")
    monkeypatch.setattr(pane_input, "attached", term.attach)
    result = remote.rpc({"operation": "answer", "session": "s1", "prompt_id": record["id"], "answer": {"choice": "yes"}})
    assert result["result"] == "delivered" and term.keys == ["1"]


def test_helper_takes_the_lease_from_the_answer_not_a_stale_snapshot(monkeypatch):
    """A tab that stops typing and answers at once: the helper's mirror still holds its lease."""
    record = permission()
    term = FakeTerm("permission-bash")
    monkeypatch.setattr(pane_input, "attached", term.attach)
    store.set_typing("s1", {"holder": "tab-a", "ttl": 10})  # mirrored by the last snapshot
    busy = remote.rpc({"operation": "answer", "session": "s1", "prompt_id": record["id"], "answer": {"choice": "yes"},
                       "typing": {"holder": "tab-b", "ttl": 10}})
    assert busy == {"result": "busy", "reason": "user typing", "code": "busy"} and term.keys == []
    result = remote.rpc({"operation": "answer", "session": "s1", "prompt_id": record["id"], "answer": {"choice": "yes"},
                         "typing": None})
    assert result["result"] == "delivered" and term.keys == ["1"]


@pytest.mark.parametrize("operation", ["answer", "input"])
def test_helper_refuses_user_actions_from_the_request_queue(state, operation):
    """Agents' CLI and MCP calls on a target go through requests/; those are never relayed."""
    queue = state / "requests"
    queue.mkdir()
    ident = "a" * 32
    (queue / (ident + ".json")).write_text(json.dumps(
        {"id": ident, "session": "s1", "operation": operation, "args": {"prompt_id": "0-1"}}))
    assert remote.snapshot(["s1"], {})["requests"] == []
    assert "error" in json.loads((queue / (ident + ".response")).read_text())


def test_hello_names_the_features():
    assert {"answer", "input", "typing"} <= set(release.FEATURES)


def test_user_actions_are_not_agent_operations():
    """Neither the relay (socket and remote requests) nor MCP offers a way to act as the user,
    beyond a PM's delegated plan answer (test_delegated_answer), which the gateway checks."""
    known = {"prompts", "session_prompts", "prompt-answer", "session_prompt_answer"}
    for operation in set(runtime.Runtime.OPERATIONS) - known:
        assert "answer" not in operation and "input" not in operation and "prompt" not in operation
    for tool in set(mcp_server.tool_table()) - known:
        assert "answer" not in tool and "input" not in tool and "prompt" not in tool
    assert runtime.Runtime.DELEGATED_CHOICES == ("yes_auto", "yes_manual", "feedback")


@pytest.mark.asyncio
async def test_relayed_user_action_is_an_unknown_operation(dashboard):
    _, rt, _ = dashboard
    for operation in ("answer", "input"):
        with pytest.raises(ValueError, match="Unknown operation"):
            await rt.operation("s1", operation, {"prompt_id": "0-1", "answer": {"choice": "yes"}})


# --- HTTP routes ---------------------------------------------------------------

@pytest_asyncio.fixture
async def dashboard(tmp_path, monkeypatch):
    monkeypatch.setenv("DEVBOX_ENVIRONMENTS", str(tmp_path / "environments.yaml"))
    monkeypatch.setenv("DEVBOX_SOCKET", str(tmp_path / "control.sock"))
    rt = runtime.Runtime()
    for name in ("s1", "pm"):
        rt.sessions[name] = {"name": name, "port": 7697, "connection": "connected", "environment": "local",
                             "target": {"type": "local"}, "cwd": str(tmp_path), "started_at": 1}
    rt.sessions["far"] = {"name": "far", "port": 7698, "connection": "connected", "environment": "workers",
                          "target": {"type": "kubernetes"}, "cwd": "/work", "started_at": 1}
    published = []
    rt.hub.publish_action = published.append
    term = FakeTerm("permission-bash")
    monkeypatch.setattr(pane_input, "attached", term.attach)
    app = server.create_app(rt)
    async with TestClient(TestServer(app), headers={"Authorization": "Bearer " + app["token"]}) as client:
        client.origin = str(client.make_url("")).rstrip("/")
        client.term, client.published = term, published
        yield client, rt, app


async def post(client, path, body, **headers):
    return await client.post(path, json=body, headers={"Origin": client.origin, **headers})


def audit(name):
    return events.read(name, "user_action")


@pytest.mark.asyncio
async def test_answer_route_delivers_audits_and_tells_other_tabs(dashboard):
    client, _, _ = dashboard
    record = permission()
    r = await post(client, "/api/sessions/s1/prompts/%s/answer" % record["id"], {"choice": "yes", "via_pm": "pm"})
    assert r.status == 200 and await r.json() == {"result": "delivered"}
    assert client.term.keys == ["1"]
    [entry] = audit("s1")
    assert {k: entry[k] for k in ("actor", "via", "viewer", "target", "prompt_id", "prompt_type", "action",
                                  "choice", "result")} == {
        "actor": "user", "via": "pm:pm", "viewer": "token", "target": "s1:0", "prompt_id": record["id"],
        "prompt_type": "permission", "action": "answer", "choice": "yes", "result": "delivered"}
    assert audit("pm")[0]["target"] == "s1:0"  # the PM's copy
    assert client.published == [{"target": "s1:0", "prompt_id": record["id"], "result": "delivered", "via": "pm:pm"}]


@pytest.mark.asyncio
async def test_stale_answer_is_409_with_the_current_prompt_and_audited(dashboard):
    client, _, _ = dashboard
    record = permission()
    r = await post(client, "/api/sessions/s1/prompts/0-99/answer", {"choice": "yes"})
    assert r.status == 409
    body = await r.json()
    assert body["error"] == "stale" and body["prompt"]["id"] == record["id"]
    assert client.term.keys == [] and audit("s1")[0]["result"] == "stale"
    assert client.published == []


@pytest.mark.parametrize("result, status", [("stale", 409), ("failed", 503)])
@pytest.mark.asyncio
async def test_what_a_stopped_answer_typed_reaches_the_dashboard_and_the_audit(dashboard, result, status):
    client, rt, _ = dashboard
    stopped = {"result": result, "reason": "question not on screen", "prompt_type": "question"}
    rt.remotes["far"] = FakeRemote(release.FEATURES, {**stopped, "typed": ["Size: Small"]})
    r = await post(client, "/api/sessions/far/prompts/0-3/answer", {"answers": {}})
    assert r.status == status and (await r.json())["typed"] == ["Size: Small"]
    assert audit("far")[-1]["typed"] == ["Size: Small"]
    rt.remotes["far"] = FakeRemote(release.FEATURES, stopped)  # an older helper doesn't say
    r = await post(client, "/api/sessions/far/prompts/0-3/answer", {"answers": {}})
    assert "typed" not in await r.json()


@pytest.mark.asyncio
async def test_busy_answer_is_423_and_audited(dashboard):
    client, _, _ = dashboard
    record = permission()
    agent_state.claim_prompt("s1", "0", record["id"])
    r = await post(client, "/api/sessions/s1/prompts/%s/answer" % record["id"], {"choice": "yes"})
    assert r.status == 423 and (await r.json())["error"] == "busy"
    agent_state.release_claim("s1", "0", record["id"])
    store.take_typing("s1", "tab-a")
    r = await post(client, "/api/sessions/s1/prompts/%s/answer" % record["id"], {"choice": "yes"})
    assert r.status == 423 and await r.json() == {"error": "busy", "reason": "user typing"}
    assert client.term.keys == [] and [e["result"] for e in audit("s1")] == ["busy", "busy"]


@pytest.mark.asyncio
async def test_input_route_types_into_the_idle_agent(dashboard):
    client, _, _ = dashboard
    idle_agent()
    client.term.current = "idle"
    r = await post(client, "/api/sessions/s1/input", {"text": "go on"})
    assert r.status == 200 and client.term.keys == ["go on", "ENTER"]
    assert audit("s1")[0]["action"] == "input" and audit("s1")[0]["text"] == "go on"


@pytest.mark.asyncio
async def test_user_action_routes_need_origin_and_json(dashboard):
    client, _, _ = dashboard
    record = permission()
    r = await client.post("/api/sessions/s1/prompts/%s/answer" % record["id"], json={"choice": "yes"})
    assert r.status == 403
    r = await client.post("/api/sessions/s1/input", data="text=hi",
                          headers={"Origin": client.origin, "Content-Type": "application/x-www-form-urlencoded"})
    assert r.status == 415
    assert client.term.keys == []


@pytest.mark.asyncio
async def test_user_action_routes_are_refused_on_the_unix_socket(dashboard):
    client, _, app = dashboard
    record = permission()
    site = web.UnixSite(client.server.runner, app["socket"])
    await site.start()
    try:
        async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=app["socket"])) as unix:
            for path, body in (("/api/sessions/s1/prompts/%s/answer" % record["id"], {"choice": "yes"}),
                               ("/api/sessions/s1/input", {"text": "hi"})):
                async with unix.post("http://devbox" + path, json=body, headers={"Origin": "http://devbox"}) as r:
                    assert r.status == 403
                async with unix.post("http://devbox/api/sessions/s1/messages", json={"kind": "update", "body": "x"},
                                     headers={"Origin": "http://devbox"}) as r:
                    assert r.status == 403
            # the thread with the user is dashboard-only too, read as well as write
            async with unix.get("http://devbox/api/sessions/s1/messages?with=user") as r:
                assert r.status == 403
    finally:
        await site.stop()
    assert client.term.keys == [] and agent_state.read_prompt("s1", "0")["status"] == "pending"


@pytest.mark.asyncio
async def test_access_only_refuses_user_actions_on_the_token_listener(dashboard, monkeypatch):
    client, _, app = dashboard
    app["user_actions"] = "access-only"
    record = permission()
    r = await post(client, "/api/sessions/s1/prompts/%s/answer" % record["id"], {"choice": "yes"})
    assert r.status == 403 and client.term.keys == []
    monkeypatch.setenv("DEVBOX_USER_ACTIONS", "sometimes")
    with pytest.raises(ValueError):
        server.create_app(runtime.Runtime())


class FakeRemote:
    def __init__(self, features, result=None, error=None):
        self.features = frozenset(features)
        self.call = AsyncMock(return_value=result, side_effect=error)


@pytest.mark.asyncio
async def test_remote_answer_goes_to_a_helper_that_names_the_feature(dashboard):
    client, rt, _ = dashboard
    rt.remotes["far"] = FakeRemote(release.FEATURES, {"result": "delivered", "prompt_type": "plan"})
    r = await post(client, "/api/sessions/far/prompts/0-3/answer", {"choice": "yes_manual"})
    assert r.status == 200
    rt.remotes["far"].call.assert_awaited_once()
    sent = rt.remotes["far"].call.await_args.args[0]
    assert sent == {"operation": "answer", "session": "far", "prompt_id": "0-3", "answer": {"choice": "yes_manual"},
                    "typing": None}  # the gateway's lease now, so a just-released one does not refuse it on the helper
    assert audit("far")[0]["prompt_type"] == "plan"
    rt.remotes["far"] = FakeRemote(set(release.FEATURES) - {"typing"}, {"result": "delivered"})
    await post(client, "/api/sessions/far/prompts/0-3/answer", {"choice": "yes"})
    assert "typing" not in rt.remotes["far"].call.await_args.args[0]  # an older helper gets what it knows


@pytest.mark.asyncio
async def test_remote_helper_without_the_feature_is_told_to_update(dashboard):
    client, rt, _ = dashboard
    rt.remotes["far"] = FakeRemote(("prompts", "branch"))
    r = await post(client, "/api/sessions/far/prompts/0-3/answer", {"choice": "yes"})
    assert r.status == 501 and "update the target helper" in (await r.json())["error"]
    rt.remotes["far"].call.assert_not_awaited()
    assert audit("far")[0]["result"] == "failed:helper"


@pytest.mark.asyncio
async def test_offline_target_is_503_and_never_queued(dashboard):
    client, rt, _ = dashboard
    r = await post(client, "/api/sessions/far/prompts/0-3/answer", {"choice": "yes"})
    assert r.status == 503 and await r.json() == {"error": "target offline"}
    rt.remotes["far"] = FakeRemote(release.FEATURES, error=RuntimeError("Target control connection closed"))
    r = await post(client, "/api/sessions/far/input", {"text": "hi", "pane": "0"})
    assert r.status == 503
    assert [e["result"] for e in audit("far")] == ["failed:offline", "failed:offline"]
    assert not (Path(store.state_dir()) / "outbox" / "far").exists()


def test_a_temporary_client_detaches_without_holding_up_the_answer(monkeypatch):
    class Client:
        terminated = False
        def terminate(self): self.terminated = True
        def wait(self, timeout=None): time.sleep(.5)  # a Zellij client takes ~2s to exit
        def kill(self): pass
    client = Client()
    monkeypatch.setattr(pane_input, "focused_panes", lambda session: [])
    monkeypatch.setattr(pane_input, "_attach_temporary_client", lambda session: client)
    started = time.monotonic()
    with pane_input.attached("kid"):
        pass
    assert client.terminated and time.monotonic() - started < .2


DESKTOP = {"X-Devbox-Client": "desktop/1.2.3"}


@pytest.mark.asyncio
async def test_a_desktop_answer_records_the_client_in_both_logs(dashboard):
    client, _, _ = dashboard
    record = permission()
    r = await post(client, "/api/sessions/s1/prompts/%s/answer" % record["id"], {"choice": "yes", "via_pm": "pm"},
                   **DESKTOP)
    assert r.status == 200
    for name in ("s1", "pm"):
        [entry] = audit(name)
        assert (entry["client"], entry["viewer"], entry["via"]) == ("desktop/1.2.3", "token", "pm:pm")


@pytest.mark.asyncio
async def test_a_desktop_message_records_the_client(dashboard):
    client, _, _ = dashboard
    r = await post(client, "/api/sessions/pm/messages", {"kind": "update", "body": "hi"}, **DESKTOP)
    assert r.status == 200
    assert audit("pm")[0]["client"] == "desktop/1.2.3"


@pytest.mark.parametrize("sent", [None, "cli", "mcp", "desktop", "desktop/", "desktop/abc", "desktop/1.2",
                                  "desktop/1.2.3 extra", "Desktop/1.2.3", "desktop/1.2.3-" + "a" * 60,
                                  "desktop/\u0661.2.3"])
@pytest.mark.asyncio
async def test_any_other_client_value_leaves_the_record_as_it_was(dashboard, sent):
    client, _, _ = dashboard
    record = permission()
    headers = {} if sent is None else {"X-Devbox-Client": sent}
    r = await post(client, "/api/sessions/s1/prompts/%s/answer" % record["id"], {"choice": "yes"}, **headers)
    assert r.status == 200
    r = await post(client, "/api/sessions/pm/messages", {"kind": "update", "body": "hi"}, **headers)
    assert r.status == 200
    assert "client" not in audit("s1")[0] and "client" not in audit("pm")[0]


@pytest.mark.parametrize("sent", ["desktop/0.1.0", "desktop/1.2.3-rc.1+build.5"])
@pytest.mark.asyncio
async def test_a_semver_desktop_version_is_recorded(dashboard, sent):
    client, _, _ = dashboard
    r = await post(client, "/api/sessions/pm/messages", {"kind": "update", "body": "hi"}, **{"X-Devbox-Client": sent})
    assert r.status == 200 and audit("pm")[0]["client"] == sent
