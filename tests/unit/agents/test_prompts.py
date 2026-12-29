"""Pending-prompt capture from recorded hook payloads, and answering recorded dialogs."""
import json
import os
import statistics
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.agents import agent_state  # noqa: E402
from devbox.agents import prompt_templates as templates  # noqa: E402
from devbox.runtime import spawn  # noqa: E402

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "hooks"
CLAUDE = FIXTURES / "claude-2.1.358"
CODEX = FIXTURES / "codex-0.160"
TRANSCRIPT = CLAUDE / "transcript-question.jsonl"
ME = os.getpid()


def flow(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def screen(name):
    return (CLAUDE / "screens" / name).read_text()


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("DEVBOX_STATE_DIR", str(tmp_path))
    (tmp_path / "sessions/s1").mkdir(parents=True)  # as the gateway does at session start; hooks never make it
    return tmp_path


def replay(events, agent="claude", pane="0", transcript=None):
    """Feed EVENTS to the store; return (event name, prompt after it) per event."""
    seen = []
    for payload in events:
        if transcript is not None:
            payload = {**payload, "transcript_path": str(transcript)}
        agent_state.record_agent_event("s1", pane, agent, payload, ME)
        seen.append((payload["hook_event_name"], agent_state.read_prompt("s1", pane)))
    return seen


def test_permission_allow_records_the_tool_and_clears_on_its_post_tool_use():
    events = flow(CLAUDE / "permission-allow.jsonl")
    seen = replay(events)
    names = [name for name, _ in seen]
    record = seen[names.index("PermissionRequest")][1]
    pre = events[names.index("PreToolUse")]
    assert record["id"] == "0-1" and record["type"] == "permission" and record["agent"] == "claude"
    assert record["tool_use_id"] == pre["tool_use_id"]
    assert record["agent_session_id"] == pre["session_id"]
    assert (record["source"], record["status"]) == ("hook", "pending")
    assert record["permission"]["tool"] == "Bash"
    assert record["permission"]["summary"] == "Create empty probe-file.txt in current directory"
    assert record["permission"]["input"]["command"] == "touch probe-file.txt"
    assert [s["type"] for s in record["permission"]["suggestions"]] == ["addDirectories", "setMode"]
    assert [c["id"] for c in record["choices"]] == ["yes", "always", "no", "no_note"]
    assert seen[names.index("Notification")][1] == record  # the follow-up notification keeps it
    assert seen[names.index("PostToolUse")][1] is None
    assert agent_state.session_status("s1")["agents"][0]["state"] == "done"


def test_a_plain_deny_fires_no_hook_and_the_next_prompt_clears_it():
    seen = replay(flow(CLAUDE / "permission-deny.jsonl"))
    assert [n for n, _ in seen] == ["UserPromptSubmit", "PreToolUse", "PermissionRequest", "Notification", "UserPromptSubmit"]
    assert seen[3][1]["type"] == "permission"
    assert seen[-1][1] is None
    assert next(c for c in templates._CHOICES["claude", "permission"] if c["id"] == "no")["resolves_without_hook"]


def test_deny_with_a_note_is_cleared_by_the_next_attempt_which_gets_a_new_id():
    seen = replay(flow(CLAUDE / "permission-deny-note.jsonl"))
    requests = [p for n, p in seen if n == "PermissionRequest"]
    assert [r["id"] for r in requests] == ["0-1", "0-2"]
    assert requests[0]["tool_use_id"] != requests[1]["tool_use_id"]
    assert requests[1]["permission"]["input"]["command"].startswith("python3 -c")
    pre_after_note = [p for n, p in seen if n == "PreToolUse"][1]
    assert pre_after_note is None
    assert seen[-1] == ("PostToolUse", None)


def test_question_keeps_the_structure_and_the_agents_last_words():
    events = flow(CLAUDE / "question-single.jsonl")
    seen = replay(events, transcript=TRANSCRIPT)
    record = next(p for n, p in seen if n == "PermissionRequest")
    asked = next(e for e in events if e["hook_event_name"] == "PermissionRequest")["tool_input"]["questions"]
    assert record["type"] == "question" and record["choices"] == []
    assert record["question"]["questions"] == asked
    assert record["context"] == "I'm asking again because the earlier answer may not have been recorded for this round, so I need your current pick."
    assert seen[-2] == ("PostToolUse", None)


def test_multi_question_record():
    seen = replay(flow(CLAUDE / "question-multi.jsonl"))
    questions = next(p for n, p in seen if n == "PermissionRequest")["question"]["questions"]
    assert [(q["header"], q["multiSelect"], len(q["options"])) for q in questions] == [("Fruits", True, 3), ("Size", False, 2)]


def test_plan_feedback_then_approval():
    seen = replay(flow(CLAUDE / "plan-feedback-approve.jsonl"))
    plans = [p for n, p in seen if n == "PermissionRequest"]
    assert [p["type"] for p in plans] == ["plan", "plan"]
    assert plans[0]["plan"]["text"].startswith("## Context")
    assert plans[0]["plan"]["path"].endswith(".md")
    assert [c["id"] for c in plans[0]["choices"]] == ["yes_auto", "yes_manual", "feedback"]
    assert plans[0]["id"] != plans[1]["id"] and plans[0]["tool_use_id"] != plans[1]["tool_use_id"]
    # Feedback fires no PostToolUse: the next PreToolUse (the plan edit) clears the first plan.
    first = [n for n, _ in seen].index("PermissionRequest")
    assert seen[first + 2] == ("PreToolUse", None)
    assert seen[-1] == ("PostToolUse", None)


@pytest.mark.parametrize("event", ["Stop", "StopFailure", "UserPromptSubmit", "SessionEnd", "Interrupt", "SessionStart"])
def test_resolving_events_clear_the_record(event):
    replay(flow(CLAUDE / "permission-allow.jsonl")[:3])
    assert agent_state.read_prompt("s1", "0")
    agent_state.record_agent_event("s1", "0", "claude", {"hook_event_name": event}, ME)
    assert agent_state.read_prompt("s1", "0") is None


def test_a_failed_tool_answers_its_permission_prompt():
    """An approved tool that fails sends PostToolUseFailure, not PostToolUse; the pane must not stay waiting."""
    events = flow(CLAUDE / "permission-allow.jsonl")
    replay(events[:3])
    failure = {**events[4], "hook_event_name": "PostToolUseFailure", "error": "Exit code 1", "is_interrupt": False}
    failure.pop("tool_response")
    agent_state.record_agent_event("s1", "0", "claude", failure, ME)
    assert agent_state.read_prompt("s1", "0") is None
    assert agent_state.session_status("s1", [])["agents"][0]["state"] == "working"


def test_a_refused_call_is_not_described_by_a_later_permission_notification():
    """Auto mode refuses a call with no PostToolUse; a dialog reported after it must not take its name."""
    events = flow(CLAUDE / "permission-allow.jsonl")
    pre = next(e for e in events if e["hook_event_name"] == "PreToolUse")
    replay(events[:events.index(pre) + 1])
    refused = {**pre, "hook_event_name": "PermissionDenied", "reason": "[Irreversible Local Destruction]"}
    agent_state.record_agent_event("s1", "0", "claude", refused, ME)
    assert agent_state.session_status("s1", [])["agents"][0]["state"] == "working"
    agent_state.record_agent_event("s1", "0", "claude",
                             {**pre, "hook_event_name": "Notification", "notification_type": "permission_prompt"}, ME)
    assert agent_state.read_prompt("s1", "0") is None


def test_post_tool_use_of_another_tool_keeps_the_record():
    events = flow(CLAUDE / "permission-allow.jsonl")
    replay(events[:3])
    agent_state.record_agent_event("s1", "0", "claude", {**events[4], "tool_use_id": "toolu_other"}, ME)
    assert agent_state.read_prompt("s1", "0")


def test_permission_request_matches_its_own_pre_tool_use_among_parallel_tools():
    pre = {"hook_event_name": "PreToolUse", "tool_name": "Bash"}
    replay([{**pre, "tool_use_id": "a", "tool_input": {"command": "ls"}},
            {**pre, "tool_use_id": "b", "tool_input": {"command": "rm x"}}])
    agent_state.record_agent_event("s1", "0", "claude", {"hook_event_name": "PermissionRequest", "tool_name": "Bash",
                                                   "tool_input": {"command": "ls"}}, ME)
    assert agent_state.read_prompt("s1", "0")["tool_use_id"] == "a"


def test_notification_without_permission_request_describes_the_last_tool():
    events = flow(CLAUDE / "permission-allow.jsonl")
    replay([events[1], events[3]])  # PreToolUse, Notification
    record = agent_state.read_prompt("s1", "0")
    assert (record["type"], record["tool_use_id"]) == ("permission", events[1]["tool_use_id"])
    assert record["permission"]["tool"] == "Bash"


def test_ids_are_never_reused_after_the_pane_ends():
    events = flow(CLAUDE / "permission-allow.jsonl")
    replay(events[:3])
    agent_state.record_agent_event("s1", "0", "claude", {"hook_event_name": "SessionEnd"}, ME)
    replay(events[:3])
    assert agent_state.read_prompt("s1", "0")["id"] == "0-2"


def test_large_inputs_are_capped():
    big = "x" * 200000
    agent_state.record_agent_event("s1", "0", "claude", {"hook_event_name": "PermissionRequest", "tool_name": "Write",
                                                   "tool_input": {"file_path": "/a", "content": big}}, ME)
    assert len(json.dumps(agent_state.read_prompt("s1", "0")["permission"]["input"])) <= agent_state.INPUT_PREVIEW_MAX + 100
    agent_state.record_agent_event("s1", "1", "claude", {"hook_event_name": "PermissionRequest", "tool_name": "ExitPlanMode",
                                                   "tool_input": {"plan": "é" * 100000}}, ME)
    assert len(agent_state.read_prompt("s1", "1")["plan"]["text"].encode()) <= agent_state.PLAN_MAX + 3


def test_context_stops_at_the_users_message_and_survives_bad_transcripts(tmp_path):
    lines = [{"type": "assistant", "message": {"content": [{"type": "text", "text": "old turn"}]}},
             {"type": "user", "message": {"content": "do it"}},
             {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash"}]}}]
    path = tmp_path / "t.jsonl"
    path.write_text("\n".join(json.dumps(x) for x in lines) + "\nnot json\n")
    assert agent_state._transcript_context(str(path)) == ""
    path.write_text(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "y" * 5000}]}}))
    assert len(agent_state._transcript_context(str(path)).encode()) <= agent_state.CONTEXT_MAX + 3
    codex = {"type": "response_item", "payload": {"type": "message", "role": "assistant",
                                                  "content": [{"type": "output_text", "text": "Running the tests."}]}}
    path.write_text(json.dumps(codex) + "\n")
    assert agent_state._transcript_context(str(path)) == "Running the tests."
    for bad in (None, 3, "relative.jsonl", str(tmp_path / "missing"), str(tmp_path)):
        assert agent_state._transcript_context(bad) == ""


def test_status_exposes_prompts_and_skips_side_files():
    replay(flow(CLAUDE / "permission-allow.jsonl")[:3])
    status = agent_state.session_status("s1")
    assert [a["pane"] for a in status["agents"]] == ["0"]
    assert status["agents"][0]["prompt"]["id"] == "0-1"
    assert status["state"] == "waiting"
    assert sorted(os.listdir(agent_state._agents_dir("s1"))) == ["0.json", "0.prompt.json", "0.seq", "0.tool.json"]


def test_an_expired_answering_lease_reads_as_pending():
    replay(flow(CLAUDE / "permission-allow.jsonl")[:3])
    path = agent_state._pane_file("s1", "0", ".prompt.json")
    record = json.loads(Path(path).read_text())
    Path(path).write_text(json.dumps({**record, "status": "answering", "lease_until": time.time() + 10}))
    assert agent_state.read_prompt("s1", "0")["status"] == "answering"
    Path(path).write_text(json.dumps({**record, "status": "answering", "lease_until": time.time() - 1}))
    assert agent_state.read_prompt("s1", "0")["status"] == "pending"
    assert "lease_until" not in agent_state.read_prompt("s1", "0")


def test_clear_prompt_checks_the_id():
    replay(flow(CLAUDE / "permission-allow.jsonl")[:3])
    assert not agent_state.clear_prompt("s1", "0", "0-9")
    assert agent_state.clear_prompt("s1", "0", "0-1")
    assert agent_state.read_prompt("s1", "0") is None


def test_dead_agent_takes_its_prompt_along():
    dead = 2 ** 22 + 1
    for payload in flow(CLAUDE / "permission-allow.jsonl")[:3]:
        agent_state.record_agent_event("s1", "0", "claude", payload, dead)
    assert agent_state.session_status("s1")["agents"] == []
    assert agent_state.read_prompt("s1", "0") is None


def test_hook_stays_fast_with_prompt_capture():
    events = flow(CLAUDE / "question-single.jsonl")
    pre, request = events[1], {**events[2], "transcript_path": str(TRANSCRIPT)}
    cost = []
    for _ in range(15):
        start = time.perf_counter()
        agent_state.record_agent_event("s1", "0", "claude", pre, ME)
        middle = time.perf_counter()
        agent_state.record_agent_event("s1", "0", "claude", request, ME)
        cost.append((time.perf_counter() - middle) - (middle - start))
    assert statistics.median(cost) < 0.020


def test_hook_stays_fast_when_the_whole_transcript_tail_must_be_parsed(tmp_path):
    entry = json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "content": "x" * 900}]}})
    path = tmp_path / "long.jsonl"
    path.write_text((entry + "\n") * (2 * agent_state.TRANSCRIPT_TAIL // len(entry)))
    events = flow(CLAUDE / "permission-allow.jsonl")
    pre, request = events[1], {**events[2], "transcript_path": str(path)}
    cost = []
    for _ in range(15):
        start = time.perf_counter()
        agent_state.record_agent_event("s1", "0", "claude", pre, ME)
        middle = time.perf_counter()
        agent_state.record_agent_event("s1", "0", "claude", request, ME)
        cost.append((time.perf_counter() - middle) - (middle - start))
    assert statistics.median(cost) < 0.020


@pytest.mark.parametrize("payload", [
    {"hook_event_name": "PermissionRequest", "tool_name": 5, "tool_input": "x", "permission_suggestions": "x"},
    {"hook_event_name": "PermissionRequest", "tool_name": "AskUserQuestion", "tool_input": {"questions": [1, {"options": [2]}]}},
    {"hook_event_name": "PermissionRequest", "tool_name": "ExitPlanMode", "tool_input": {"plan": 7}, "transcript_path": "/"},
    {"hook_event_name": "PostToolUse", "tool_use_id": ["x"]},
])
def test_odd_payloads_still_record(payload):
    agent_state.record_agent_event("s1", "0", "claude", payload, ME)
    assert agent_state.session_status("s1")["agents"][0]["agent"] == "claude"


def test_malformed_permission_request_still_records_the_state():
    # "options": 5 raised inside prompt capture before it was hardened.
    payload = {"hook_event_name": "PermissionRequest", "tool_name": "AskUserQuestion",
               "tool_input": {"questions": [{"question": "Q?", "options": 5}, "x"]}}
    agent_state.record_agent_event("s1", "0", "claude", payload, ME)
    assert agent_state.session_status("s1")["agents"][0]["state"] == "waiting"
    assert agent_state.read_prompt("s1", "0")["question"]["questions"][0]["options"] == []


def test_a_failing_prompt_step_never_blocks_the_state_update(monkeypatch, capsys):
    monkeypatch.setattr(agent_state, "_update_prompt", mock.Mock(side_effect=RuntimeError("boom")))
    agent_state.record_agent_event("s1", "0", "claude", flow(CLAUDE / "permission-allow.jsonl")[2], ME)
    assert agent_state.session_status("s1")["agents"][0]["state"] == "waiting"
    assert capsys.readouterr().err == ""
    monkeypatch.setenv("DEVBOX_STATUS_DEBUG", "1")
    agent_state.record_agent_event("s1", "0", "claude", {"hook_event_name": "Stop"}, ME)
    assert agent_state.session_status("s1")["agents"][0]["state"] == "done"
    assert "RuntimeError: boom" in capsys.readouterr().err


def test_corrupt_side_files_are_ignored():
    os.makedirs(agent_state._agents_dir("s1"))
    for suffix in (".tool.json", ".prompt.json", ".seq"):
        Path(agent_state._pane_file("s1", "0", suffix)).write_text("{garbage")
    replay(flow(CLAUDE / "permission-allow.jsonl")[:3])
    assert agent_state.read_prompt("s1", "0")["id"] == "0-1"


# --- Codex (payloads built from the 0.160 hook schemas; unverified) ---------

@pytest.mark.parametrize("name", ["permission", "input"])
def test_codex_fixtures_fit_the_binarys_schemas(name):
    files = {"SessionStart": "session-start", "UserPromptSubmit": "user-prompt-submit", "PreToolUse": "pre-tool-use",
             "PermissionRequest": "permission-request", "PostToolUse": "post-tool-use", "Stop": "stop"}
    for payload in flow(CODEX / (name + ".jsonl")):
        schema = json.loads((CODEX / "schemas" / (files[payload["hook_event_name"]] + ".input.json")).read_text())
        assert set(schema["required"]) <= set(payload) <= set(schema["properties"]), payload["hook_event_name"]


def test_codex_permission_takes_its_tool_use_id_from_pre_tool_use():
    events = flow(CODEX / "permission.jsonl")
    seen = replay(events, agent="codex")
    record = next(p for n, p in seen if n == "PermissionRequest")
    assert (record["agent"], record["type"], record["template"]) == ("codex", "permission", "codex/0.160")
    assert record["tool_use_id"] == events[2]["tool_use_id"]
    assert record["permission"]["input"] == {"command": "touch probe-file.txt"}
    assert [c["id"] for c in record["choices"]] == ["yes", "always", "no_note"]
    assert seen[4] == ("PostToolUse", None)


def test_codex_idle_input_is_derived_not_stored():
    replay(flow(CODEX / "input.jsonl"), agent="codex")
    agent = agent_state.session_status("s1")["agents"][0]
    assert agent["state"] == "done" and "prompt" not in agent


def test_a_prefilled_suggestion_is_not_an_empty_input_box():
    """2.1.358 ghost text reads as typed text on screen, so idle input must wait rather than type into it."""
    assert templates.idle_box("claude", screen("claude-idle.txt"))
    assert not templates.idle_box("claude", screen("claude-idle-suggestion.txt"))


# --- folder trust -----------------------------------------------------------

def test_trust_record_from_the_screen_appears_within_20_seconds(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(spawn, "live_sessions", lambda env=None: ["s1"])
    monkeypatch.setattr(spawn.pane_input, "dump_screen", lambda session, pane: screen("claude-trust.txt"))
    spawn._watch_trust("s1", "/home/user/untrusted", sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0])
    record = agent_state.read_prompt("s1", "0")
    assert now[0] <= 20
    assert (record["type"], record["source"], record["trust"]) == ("trust", "screen", {"path": "/home/user/untrusted"})
    agent = agent_state.session_status("s1")["agents"][0]
    assert (agent["state"], agent["prompt"]["id"]) == ("waiting", "0-1")
    agent_state.record_agent_event("s1", "0", "claude", flow(CLAUDE / "session-start.jsonl")[0], ME)
    assert agent_state.read_prompt("s1", "0") is None


def test_no_trust_record_once_the_agent_reported(monkeypatch):
    now = [0.0]
    agent_state.record_agent_event("s1", "0", "claude", flow(CLAUDE / "session-start.jsonl")[0], ME)
    dump = mock.Mock(return_value=screen("claude-trust.txt"))
    monkeypatch.setattr(spawn, "live_sessions", lambda env=None: ["s1"])
    monkeypatch.setattr(spawn.pane_input, "dump_screen", dump)
    spawn._watch_trust("s1", "/x", sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0])
    assert not dump.called and agent_state.read_prompt("s1", "0") is None


def test_trust_watch_gives_up_on_other_screens(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(spawn, "live_sessions", lambda env=None: ["s1"])
    monkeypatch.setattr(spawn.pane_input, "dump_screen", lambda session, pane: screen("claude-plan.txt"))
    spawn._watch_trust("s1", "/x", sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0])
    assert agent_state.read_prompt("s1", "0") is None and now[0] >= spawn.TRUST_UNTIL


# --- answering recorded dialogs ---------------------------------------------

def keys(record, answer, screens):
    """Resolve ANSWER's steps; SCREENS maps a step index to the screen from then on."""
    out, current = [], None
    for i, step in enumerate(templates.steps(record, answer)):
        current = screens.get(i, current)
        out += templates.resolve(record, step, current)
    return out


PERMISSION = {"agent": "claude", "type": "permission"}
PLAN = {"agent": "claude", "type": "plan"}


# The digit shown next to each choice: the dialog offers "switch to auto mode" above No, a file dialog doesn't.
DIGITS = {"claude-permission-bash.txt": {"yes": "1", "always": "2", "no": "4"},
          "claude-permission-prefix.txt": {"yes": "1", "always": "2", "no": "4"},
          "claude-permission-write.txt": {"yes": "1", "always": "2", "no": "3"}}


@pytest.mark.parametrize("choice", ["yes", "always", "no"])
def test_permission_digits_come_from_the_screen(choice):
    for name, digits in DIGITS.items():
        assert keys(PERMISSION, {"choice": choice}, {0: screen(name)}) == [digits[choice]]


def test_permission_deny_with_note():
    assert keys(PERMISSION, {"choice": "no_note", "text": "use a python\none-liner"},
                {0: screen("claude-permission-bash.txt")}) == ["DOWN", "DOWN", "DOWN", "TAB", "use a python one-liner", "ENTER"]


def test_plan_choices():
    assert keys(PLAN, {"choice": "yes_auto"}, {0: screen("claude-plan.txt")}) == ["1"]
    assert keys(PLAN, {"choice": "yes_manual"}, {0: screen("claude-plan.txt")}) == ["2"]
    assert keys(PLAN, {"choice": "feedback", "text": "make step 3 use cat"},
                {0: screen("claude-plan.txt")}) == ["3", "make step 3 use cat", "ENTER"]
    with pytest.raises(ValueError):
        templates.steps(PLAN, {"choice": "feedback"})


def test_trust_choice():
    assert keys({"agent": "claude", "type": "trust"}, {"choice": "trust"}, {0: screen("claude-trust.txt")}) == ["DOWN", "ENTER"]


def test_wrong_dialog_on_screen_is_refused():
    with pytest.raises(templates.Mismatch):
        keys(PLAN, {"choice": "yes_manual"}, {0: screen("claude-permission-bash.txt")})
    with pytest.raises(templates.Mismatch):
        keys(PERMISSION, {"choice": "yes"}, {0: screen("claude-plan.txt")})
    with pytest.raises(templates.Mismatch):
        keys({"agent": "claude", "type": "trust"}, {"choice": "trust"}, {0: screen("claude-permission-bash.txt")})


def question_record(name):
    events = flow(CLAUDE / name)
    request = next(e for e in events if e["hook_event_name"] == "PermissionRequest")
    return {"agent": "claude", "type": "question", "question": {"questions": request["tool_input"]["questions"]}}


def test_single_question_is_one_digit():
    record = question_record("question-single.jsonl")
    answer = {"answers": {"Which color should the probe use?": "Blue"}}
    assert keys(record, answer, {0: screen("claude-question-single.txt")}) == ["2"]


def test_multi_question_multi_select_and_free_text_with_review():
    record = question_record("question-multi.jsonl")
    answer = {"answers": {"Which fruits should the probe pack?": ["Cherry", "Apple"], "What size box?": {"text": "medium"}}}
    steps = templates.steps(record, answer)
    assert len(steps) == 11
    # The screen changes after Tab (step 3) and after Enter on the free text (step 7).
    screens = {0: screen("claude-question-multi-tab1.txt"), 4: screen("claude-question-multi-tab2.txt"),
               8: screen("claude-question-multi-review.txt")}
    assert keys(record, answer, screens) == ["1", "3", "TAB", "3", "medium", "ENTER", "1"]


def test_review_screen_that_disagrees_refuses_submit():
    record = question_record("question-multi.jsonl")
    answer = {"answers": {"Which fruits should the probe pack?": ["Apple"], "What size box?": "Small"}}
    steps = templates.steps(record, answer)
    review = next(s for s in steps if "review" in s)
    with pytest.raises(templates.Mismatch):
        templates.resolve(record, review, screen("claude-question-multi-review.txt"))


def test_answers_must_match_the_question():
    record = question_record("question-multi.jsonl")
    for bad in ({"answers": {"Which fruits should the probe pack?": ["Apple"]}},
                {"answers": {"Which fruits should the probe pack?": ["Kiwi"], "What size box?": "Small"}},
                {"answers": {"Which fruits should the probe pack?": ["Apple"], "What size box?": ["Small", "Large"]}},
                {"answers": {"Which fruits should the probe pack?": {"text": "kiwi"}, "What size box?": "Small"}}):
        with pytest.raises(ValueError):
            templates.steps(record, bad)


def test_a_label_missing_from_the_screen_is_refused():
    record = question_record("question-single.jsonl")
    with pytest.raises(templates.Mismatch):
        keys(record, {"answers": {"Which color should the probe use?": "Blue"}}, {0: screen("claude-plan.txt")})


def test_every_recorded_screen_matches_only_its_own_signature():
    expected = {"claude-permission-bash.txt": "permission", "claude-permission-prefix.txt": "permission",
                "claude-permission-write.txt": "permission", "claude-permission-amend.txt": "permission",
                "claude-plan.txt": "plan", "claude-plan-feedback.txt": "plan", "claude-trust.txt": "trust",
                "claude-plan-narrow.txt": "plan", "claude-permission-narrow.txt": "permission",
                "claude-permission-narrow-label.txt": "permission", "claude-plan-auto-mode.txt": "plan",
                "claude-question-multi-review.txt": "review"}
    for name, kind in expected.items():
        matched = [k for k in ("permission", "plan", "trust", "review") if templates.signature_matches("claude", k, screen(name))]
        assert matched == [kind], name


def test_always_picks_the_rule_row_not_the_auto_mode_row():
    assert keys(PERMISSION, {"choice": "always"}, {0: screen("claude-permission-auto-mode.txt")}) == ["2"]
    assert keys(PERMISSION, {"choice": "yes"}, {0: screen("claude-permission-auto-mode.txt")}) == ["1"]


def test_always_refuses_a_screen_with_only_the_mode_row():
    with pytest.raises(templates.Mismatch):
        keys(PERMISSION, {"choice": "always"}, {0: screen("claude-permission-mode-only.txt")})


# --- narrow panes: dialog text wrapped across lines --------------------------

def test_a_signature_wrapped_across_lines_still_matches():
    assert templates.signature_matches("claude", "plan", screen("claude-plan-narrow.txt"))
    assert templates.signature_matches("claude", "permission", screen("claude-permission-narrow.txt"))
    assert keys(PLAN, {"choice": "yes_manual"}, {0: screen("claude-plan-narrow.txt")}) == ["2"]


def test_a_prefix_label_wrapped_after_its_digit_resolves():
    assert keys(PERMISSION, {"choice": "always"}, {0: screen("claude-permission-narrow.txt")}) == ["2"]
    assert keys(PERMISSION, {"choice": "no"}, {0: screen("claude-permission-narrow.txt")}) == ["3"]


def test_an_exact_label_wrapped_onto_the_next_line_resolves():
    row = {"digit": "Yes, and don’t ask again for: python3 /home/user/probe/*"}
    assert templates.resolve(PERMISSION, row, screen("claude-permission-narrow-label.txt")) == ["2"]
    assert templates.resolve(PERMISSION, {"digit": "Yes"}, screen("claude-permission-narrow-label.txt")) == ["1"]


def test_a_description_under_a_row_does_not_change_its_exact_label():
    assert keys(PLAN, {"choice": "feedback", "text": "x"}, {0: screen("claude-plan-narrow.txt")})[0] == "3"


def test_move_to_finds_a_wrapped_row():
    step = {"move_to": "Yes, and don’t ask again for: python3 /home/user/probe/*"}
    assert templates.resolve(PERMISSION, step, screen("claude-permission-narrow-label.txt")) == ["DOWN"]


def test_plan_approval_where_claude_offers_auto_mode():
    # Claude words choice 1 "Yes, and use auto mode" when auto mode is available, and the
    # plan's own numbered steps above the dialog reuse the digits.
    shown = {0: screen("claude-plan-auto-mode.txt")}
    assert keys(PLAN, {"choice": "yes_auto"}, shown) == ["1"]
    assert keys(PLAN, {"choice": "yes_manual"}, shown) == ["2"]
    assert keys(PLAN, {"choice": "feedback", "text": "split it"}, shown) == ["3", "split it", "ENTER"]


# --- recorded at phone width: 48 columns -------------------------------------

def test_dialogs_recorded_at_48_columns_resolve():
    shown = {0: screen("claude-permission-48x40.txt")}
    assert [keys(PERMISSION, {"choice": c}, shown) for c in ("yes", "always", "no")] == [["1"], ["2"], ["4"]]
    assert keys(PERMISSION, {"choice": "no_note", "text": "x"}, shown) == ["DOWN"] * 3 + ["TAB", "x", "ENTER"]
    for name in ("claude-plan-48x40.txt", "claude-plan-48x22.txt"):
        assert [keys(PLAN, {"choice": c}, {0: screen(name)}) for c in ("yes_auto", "yes_manual")] == [["1"], ["2"]]
        assert keys(PLAN, {"choice": "feedback", "text": "x"}, {0: screen(name)}) == ["3", "x", "ENTER"]
    assert keys({"agent": "claude", "type": "trust"}, {"choice": "trust"},
                {0: screen("claude-trust-48x40.txt")}) == ["DOWN", "ENTER"]


def odd_question():
    """A path broken mid-word, a numbered list, a table, and a description that starts with a number."""
    return json.loads((CLAUDE / "walks/questions.json").read_text())["odd"]


def odd_keys(questions, shown):
    record = {"agent": "claude", "type": "question", "question": {"questions": questions}}
    return keys(record, {"answers": {questions[0]["question"]: questions[0]["options"][0]["label"]}}, {0: shown})


def test_a_question_and_label_broken_mid_word_resolve():
    assert odd_keys(odd_question(), screen("claude-question-odd-48x30.txt")) == ["1"]


@pytest.mark.parametrize("change", [
    lambda q: q.update(question=q["question"].replace("code", "cope")),
    lambda q: q.update(question="Not now: " + q["question"]),
    lambda q: q.update(question=q["question"][20:]),
    lambda q: q["options"][1].update(label="Use all of them")])
def test_a_question_that_differs_from_the_dialog_is_refused(change):
    questions = odd_question()
    change(questions[0])
    with pytest.raises(templates.Mismatch):
        odd_keys(questions, screen("claude-question-odd-48x30.txt"))


def test_a_question_only_quoted_in_the_transcript_is_refused():
    record = question_record("question-single.jsonl")
    asked = "Which color should the probe use?"
    other = screen("claude-question-single.txt").replace("  " + asked + "\n  ❯ 1.", "  Delete the old colors?\n  ❯ 1.")
    assert asked in other and "Delete the old colors?" in other
    with pytest.raises(templates.Mismatch):
        keys(record, {"answers": {asked: "Blue"}}, {0: other})


def test_option_previews_do_not_join_the_labels():
    shown = screen("claude-question-preview.txt")
    assert templates._digit_for(shown, "Cause resolves + explicit (Recommended)") == "1"
    assert templates._digit_for(shown, "Cause resolves only") == "2"
    assert templates._digit_for(shown, "Keep ack-on-view, add Handled") == "3"
