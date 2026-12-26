import importlib
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.messaging import messages


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("DEVBOX_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("DEVBOX_CONFIG", str(tmp_path / "config.toml"))
    # These tests pin the digest and done urgency from before the wake filter, which this override
    # restores; test_wake_filter.py covers the filter. In local.toml, so write_config leaves it alone.
    (tmp_path / "local.toml").write_text("[messages]\nwake_filter = false\n")
    return tmp_path


SENDER = {"session": "pm", "pane": "2"}


def test_ids_are_a_per_session_sequence():
    assert [messages.deliver("a", SENDER, None, "update", "x") for _ in range(3)] == [1, 2, 3]
    assert messages.deliver("b", SENDER, None, "update", "x") == 1


def test_rejects_bad_kind_empty_and_oversized_bodies():
    for kind, body in (("chat", "x"), ("update", "  "), ("update", "x" * (messages.MAX_BODY + 1))):
        with pytest.raises(ValueError):
            messages.deliver("a", SENDER, None, kind, body)
    with pytest.raises(ValueError):
        messages.deliver("a", {"session": "../x"}, None, "update", "x")


def test_an_old_record_reads_as_an_envelope_with_defaults():
    old = {"id": 4, "at": 1700000000.5, "kind": "question", "body": "which table?",
           "from": {"session": "c", "pane": "0"}, "read_at": None}
    assert messages.envelope(old) == {"id": 4, "from": {"session": "c", "pane": "0"}, "to": {}, "kind": "question",
                                      "urgency": "wake", "body": "which table?", "refs": {}, "rollup": [],
                                      "sent_at": 1700000000.5}


def test_refs_and_rollup_are_stored_only_when_given():
    messages.deliver("a", SENDER, None, "update", "plain")
    messages.deliver("a", SENDER, None, "update", "about a PR", refs={"pr": "o/r#3", "run": None, "children": []},
                     rollup=[1])
    plain, about = messages.inbox("a")
    assert "refs" not in plain and "rollup" not in plain
    assert messages.envelope(about)["refs"] == {"pr": "o/r#3"} and about["rollup"] == [1]


@pytest.mark.parametrize("refs, rollup", [({"issue": 3}, None), ({"pr": 12}, None), ({"run": [1]}, None),
                                          ({"children": "a"}, None), ({"children": ["../x"]}, None),
                                          (["o/r#1"], None), (None, "1"), (None, [True]), (None, ["1"])])
def test_bad_refs_and_rollup_are_refused(refs, rollup):
    with pytest.raises(ValueError):
        messages.deliver("a", SENDER, None, "update", "x", refs=refs, rollup=rollup)
    assert messages.inbox("a") == []


def test_pane_targeted_messages_reach_only_that_pane():
    messages.deliver("a", SENDER, "3", "question", "for three")
    messages.deliver("a", SENDER, None, "update", "for anyone")
    assert [m["body"] for m in messages.inbox("a", "3")] == ["for three", "for anyone"]
    assert [m["body"] for m in messages.inbox("a", "4")] == ["for anyone"]
    assert len(messages.inbox("a")) == 2


def rendered(kind):
    messages.deliver("a", SENDER, None, kind, "body")
    return messages.render(messages.envelope(messages.inbox("a")[-1]))


def test_a_question_keeps_the_generic_reply_suffix():
    assert rendered("question").endswith("body  (reply: devbox-msg send pm:2 --kind ... '...')")


def test_a_review_tells_the_child_to_push_and_a_contract_needs_no_reply():
    review, contract = rendered("review"), rendered("contract")
    assert "push the fixes, devbox reports the PR" in review and "devbox-msg send pm:2" in review
    assert "no reply needed" in contract and "--kind blocker" in contract
    assert "--kind ... '...'" not in review + contract


def test_ack_marks_read_and_unread_filter():
    for _ in range(3):
        messages.deliver("a", SENDER, None, "update", "x")
    assert messages.ack("a", ids=[2]) == [2]
    assert [m["id"] for m in messages.inbox("a", unread=True)] == [1, 3]
    assert messages.ack("a") == [1, 3]
    assert messages.unread_count("a") == 0


def test_pending_urgent_only():
    messages.deliver("a", SENDER, None, "update", "fyi")
    messages.deliver("a", SENDER, None, "blocker", "stuck")
    assert [m["kind"] for m in messages.pending("a", "1", urgent_only=True)] == ["blocker"]


def test_messages_survive_a_restart():
    messages.deliver("a", SENDER, None, "question", "still there?")
    importlib.reload(messages)
    assert messages.inbox("a")[0]["body"] == "still there?"


def status(*agents):
    return {"agents": [{"pane": p, "agent": "claude", "state": s} for p, s in agents]}


def test_nudge_types_once_into_an_idle_agent():
    typed = []
    messages.deliver("a", SENDER, None, "question", "q")
    later = time.time() + messages.NUDGE_AFTER + 1
    assert messages.nudge_due("a", lambda: status(("3", "idle")), lambda *a: typed.append(a), now=later) == ["3"]
    for _ in range(50):
        if typed:
            break
        time.sleep(0.01)
    assert typed == [("a", "3", "1 devbox message from pm (question)")]
    assert messages.nudge_due("a", lambda: status(("3", "idle")), lambda *a: typed.append(a), now=later) == []


def test_nudge_keeps_the_command_for_an_agent_without_prompt_hooks():
    typed = []
    messages.deliver("a", SENDER, None, "question", "q")
    later = time.time() + messages.NUDGE_AFTER + 1
    cli_only = {"agents": [{"pane": "3", "agent": "plain-cli", "state": "idle"}]}
    assert messages.nudge_due("a", lambda: cli_only, lambda *a: typed.append(a), now=later) == ["3"]
    for _ in range(50):
        if typed:
            break
        time.sleep(0.01)
    assert typed == [("a", "3", "1 devbox message from pm (question): run devbox-msg inbox --unread")]


@pytest.mark.parametrize("agents", [(("3", "working"),), (("3", "waiting"),), (("3", "idle"), ("4", "idle")), ()])
def test_nudge_never_types_into_busy_or_ambiguous_sessions(agents):
    messages.deliver("a", SENDER, None, "question", "q")
    later = time.time() + messages.NUDGE_AFTER + 1
    assert messages.nudge_due("a", lambda: status(*agents), lambda *a: pytest.fail("typed"), now=later) == []


def test_nudge_waits_and_skips_inbox_only_kinds():
    messages.deliver("a", SENDER, None, "done", "finished")
    messages.deliver("a", SENDER, None, "question", "fresh")
    called = []
    assert messages.nudge_due("a", lambda: called.append(1), now=time.time() + 1) == []
    assert called == []


# --- configurable urgency ---------------------------------------------------

def urgent(name="a", kind="update", **kw):
    messages.deliver(name, SENDER, None, kind, "x", **kw)
    return messages.inbox(name)[-1]["urgent"]


def write_config(state, text):
    (state / "config.toml").write_text(text)


def test_defaults_match_the_old_kinds():
    assert [urgent(kind=k) for k in messages.KINDS] == [k in messages.URGENT for k in messages.KINDS]


def test_message_flag_overrides_the_kind():
    assert urgent(kind="update", urgency="urgent") is True
    assert urgent(kind="question", urgency="quiet") is False
    with pytest.raises(ValueError):
        messages.deliver("a", SENDER, None, "update", "x", urgency="loud")


def test_session_setting_beats_user_config_and_quiet_beats_nudge(state):
    from devbox.store import devbox_store as store
    write_config(state, '[messages]\nnudge = ["update", "review"]\n')
    store.update_meta("a", {"messages": {"nudge": ["done", "question"], "quiet": ["question", "review"]}})
    assert urgent(kind="done") is True       # session nudge, not in the user config
    assert urgent(kind="question") is False  # quiet beats nudge within the session
    assert urgent(kind="review") is False    # session quiet beats the user config
    assert urgent(kind="update") is True     # unnamed by the session: the user config decides


def test_user_config_replaces_the_default_set(state):
    write_config(state, '[messages]\nnudge = ["done", "update"]\n')
    assert [urgent(kind=k) for k in ("done", "update", "question")] == [True, True, False]


def test_message_flag_beats_session_setting(state):
    from devbox.store import devbox_store as store
    store.update_meta("a", {"messages": {"quiet": ["blocker"]}})
    assert urgent(kind="blocker") is False
    assert urgent(kind="blocker", urgency="urgent") is True


def test_a_parent_session_nudges_on_done_by_default():
    from devbox.store import devbox_store as store
    assert urgent("pm", "done") is False
    store.update_meta("kid", {"parent": "pm"})
    assert urgent("pm", "done") is True
    assert urgent("pm", "update") is False


def test_broken_user_config_falls_back_to_defaults(state):
    write_config(state, "[messages\nnudge = ")
    assert urgent(kind="question") is True and urgent(kind="done") is False


def test_legacy_messages_without_a_stamp_use_the_kind():
    assert messages.is_urgent({"kind": "question"}) is True
    assert messages.is_urgent({"kind": "done"}) is False
    assert messages.is_urgent({"kind": "question", "urgent": False}) is False


def test_pending_and_nudge_follow_the_stamp():
    messages.deliver("a", SENDER, None, "update", "act now", urgency="urgent")
    messages.deliver("a", SENDER, None, "question", "meh", urgency="quiet")
    assert [m["body"] for m in messages.pending("a", "1", urgent_only=True)] == ["act now"]
    typed = []
    later = time.time() + messages.NUDGE_AFTER + 1
    assert messages.nudge_due("a", lambda: status(("3", "idle")), lambda *a: typed.append(a), now=later) == ["3"]
    for _ in range(50):
        if typed:
            break
        time.sleep(0.01)
    assert typed == [("a", "3", "1 devbox message from pm (update)")]


def test_batch_waits_for_quiet_then_sends_one_line(state):
    for _ in range(3):
        messages.deliver("a", SENDER, None, "question", "q")
    t0 = time.time()
    typed = []
    send = lambda *a: typed.append(a)
    # newest message is only 5s old at t0+35 -> wait for batch_window (10s)
    for m in messages._all("a"):
        m["at"] = t0 - 35 + (30 if m["id"] == 3 else 0)
        messages._write("a", m)
    assert messages.nudge_due("a", lambda: status(("3", "idle")), send, now=t0) == []
    assert messages.nudge_due("a", lambda: status(("3", "idle")), send, now=t0 + 6) == ["3"]
    for _ in range(50):
        if typed:
            break
        time.sleep(0.01)
    assert typed == [("a", "3", "3 devbox messages from pm (question)")]


def test_batch_is_capped_so_a_stream_cannot_postpone_the_nudge():
    messages.deliver("a", SENDER, None, "question", "old")
    messages.deliver("a", SENDER, None, "question", "new")
    t0 = time.time()
    for m in messages._all("a"):
        m["at"] = t0 - (41 if m["id"] == 1 else 1)
        messages._write("a", m)
    assert messages.nudge_due("a", lambda: status(("3", "idle")), lambda *a: None, now=t0) == ["3"]


def test_nudge_after_and_batch_window_come_from_user_config(state):
    write_config(state, "[messages]\nnudge_after = 5\nbatch_window = 0\n")
    messages.deliver("a", SENDER, None, "question", "q")
    assert messages.nudge_due("a", lambda: status(("3", "idle")), lambda *a: None, now=time.time() + 6) == ["3"]


# --- PM digest ----------------------------------------------------------------

import os

from devbox.store import devbox_store as store
from devbox.store import events

PERMISSION = {"choices": {"yes": "Yes", "always": "Yes, and always allow", "no": "No"}, "options": []}


def started_digest():
    """A PM whose digest cursor started a little in the past; returns the time to judge at."""
    os.makedirs(store.session_dir("pm"), exist_ok=True)
    messages._set_digest_cursor("pm", time.time(), None)
    return time.time() + 60  # long after every event below: the batch is due


def pr(child, ref, to, frm="ready"):
    events.append("pm", "pr", child=child, ref=ref, url="u", title="t", **{"from": frm, "to": to})


def test_digest_is_one_message_per_batch_and_reports_each_event_once():
    events.append("pm", "pr", ref="old#1", to="merged")  # before the digest started: never replayed
    now = started_digest()
    assert messages.digest_due("pm", now=now) is None
    pr("billing-api", "acme/billing#41", "checks_failed")
    pr("billing-ui", "acme/billing#42", "merge_ready")
    pr("billing-docs", "acme/billing#43", "merge_ready", "approved")
    pr("billing-docs", "acme/billing#43", "merged", "merge_ready")
    events.append("pm", "user_action", action="answer")  # audit records are not digest news
    body, urgent, _, _ = messages.digest_due("pm", now=now)
    assert body == ("billing-api: acme/billing#41 checks failed · billing-ui: acme/billing#42 is merge-ready · "
                    "billing-docs: acme/billing#43 merged")
    assert urgent  # a merge and failed checks wake the PM
    assert messages.digest_due("pm", now=now + 60) is None


def test_digest_waits_for_the_batch_window():
    started_digest()
    pr("c", "o/r#1", "approved")
    t0 = time.time()
    assert messages.digest_due("pm", now=t0 + 5) is None  # the oldest has not waited nudge_after
    body, urgent, _, _ = messages.digest_due("pm", now=t0 + 45)
    assert body == "c: o/r#1 is approved" and not urgent


def test_digest_names_the_chosen_label_never_typed_text():
    now = started_digest()
    events.append("api", "user_action", prompt_id="0-1", choice="always", result="delivered", text=None)
    events.append("ui", "user_action", prompt_id="0-2", choice="yes_auto", result="delivered")
    events.append("docs", "user_action", prompt_id="0-3", choice="no_note", result="delivered", text="use the other table")
    events.append("q", "user_action", prompt_id="0-5", answers={"Which?": "SQLite"}, result="delivered")
    events.append("q2", "user_action", prompt_id="0-6", answers={"Which?": {"text": "my own secret words"}},
                  result="delivered")
    events.append("gone", "user_action", prompt_id="0-4", choice="yes", result="stale")
    for child, ident, kind, labels in (
            ("api", "0-1", "permission", PERMISSION),
            ("ui", "0-2", "plan", {"choices": {"yes_auto": "Yes, auto-accept edits"}, "options": []}),
            ("docs", "0-3", "permission", PERMISSION),
            ("gone", "0-4", "permission", PERMISSION),
            ("q", "0-5", "question", {"choices": {}, "options": ["Postgres", "SQLite"]}),
            ("q2", "0-6", "question", {"choices": {}, "options": ["Postgres", "SQLite"]})):
        events.append("pm", "prompt", child=child, action="ended", prompt_id=ident, prompt_type=kind, labels=labels)
    body, urgent, _, _ = messages.digest_due("pm", now=now)
    assert body.split(" · ") == [
        "api: the user answered a permission prompt (Yes, and always allow)",
        "ui: the user approved the plan (Yes, auto-accept edits)",
        "docs: the user answered a permission prompt",
        "gone: a permission prompt was cleared in the terminal",
        "q: the user answered the question (SQLite)",
        "q2: the user answered the question"]
    assert "other table" not in body and "secret" not in body and not urgent


def test_digest_lists_a_child_waiting_on_a_prompt_that_also_messaged_the_pm():
    now = started_digest()
    messages.deliver("pm", {"session": "api"}, None, "question", "which table?")
    events.append("pm", "prompt", child="api", action="opened", prompt_id="0-1", prompt_type="permission")
    events.append("pm", "prompt", child="ui", action="opened", prompt_id="0-2", prompt_type="plan")
    events.append("pm", "prompt", child="ui", action="ended", prompt_id="0-2", prompt_type="plan", labels={})
    events.append("pm", "child_ended", child="old", pr="o/r#9")
    events.append("pm", "membership", action="adopt", child="stray", parent="pm", actor="user", via="dashboard")
    messages.deliver("pm", {"session": "docs"}, None, "question", "ok?")
    body, urgent, _, _ = messages.digest_due("pm", waiting={"api": ["permission"], "docs": ["plan"]}, now=now + 600)
    assert body.split(" · ") == [
        "api is waiting on a permission prompt and messaged you (#1)",
        "ui: a plan approval was cleared in the terminal",  # opened and ended in one batch: one line
        "old ended (o/r#9)",
        "stray joined",
        "docs is waiting on a plan approval and messaged you (#2)"]
    assert urgent


def test_digest_reads_the_log_only_after_an_append(monkeypatch):
    now = started_digest()
    events.append("pm", "user_action", action="answer")
    reads = []
    real = events.read
    monkeypatch.setattr(events, "read", lambda *a, **k: reads.append(a) or real(*a, **k))
    assert messages.digest_due("pm", now=now) is None
    assert messages.digest_due("pm", now=now) is None
    assert len(reads) == 1  # the audit-only append was read once, then skipped
    pr("c", "o/r#1", "merged")
    assert messages.digest_due("pm", now=now + 60)[0] == "c: o/r#1 merged"


def test_a_first_digest_covers_events_since_the_server_started():
    os.makedirs(store.session_dir("pm"), exist_ok=True)
    events.append("pm", "pr", child="c", ref="old#1", to="merged")
    started = time.time()
    pr("c", "o/r#2", "merged")
    assert not messages.has_digest("pm")
    body, _, _, _ = messages.digest_due("pm", now=time.time() + 60, since=started)
    assert body == "c: o/r#2 merged" and messages.has_digest("pm")


def test_a_burst_of_answered_prompts_folds_into_one_quiet_line():
    now = started_digest()
    for i in range(4):
        events.append("pm", "prompt", child="c", action="opened", prompt_id="0-%d" % i, prompt_type="question")
        events.append("pm", "prompt", child="c", action="ended", prompt_id="0-%d" % i, prompt_type="question", labels={})
    events.append("pm", "prompt", child="c", action="opened", prompt_id="0-9", prompt_type="question")
    body, urgent, _, _ = messages.digest_due("pm", waiting={"c": ["question"]}, now=now + 600)
    assert body == "c: 4 questions answered, now waiting on a question"
    assert urgent  # the last one is still pending, past waiting_after


def test_a_young_pending_prompt_holds_the_batch_and_wakes_nobody():
    now = started_digest()
    events.append("pm", "prompt", child="c", action="opened", prompt_id="0-1", prompt_type="question")
    assert messages.digest_due("pm", waiting={"c": ["question"]}, now=now) is None  # waited < waiting_after
    events.append("pm", "prompt", child="c", action="ended", prompt_id="0-1", prompt_type="question", labels={})
    body, urgent, _, _ = messages.digest_due("pm", waiting={}, now=now)
    assert body == "c: a question was cleared in the terminal" and not urgent


def test_a_prompt_the_user_is_typing_into_is_reported_without_waking_the_pm():
    now = started_digest()
    store.ensure_uid("c", create=True)
    events.append("pm", "prompt", child="c", action="opened", prompt_id="0-1", prompt_type="plan")
    store.take_typing("c", "dash")
    body, urgent, _, _ = messages.digest_due("pm", waiting={"c": ["plan"]}, now=now + 600)
    assert body == "c is waiting on a plan approval" and not urgent
    store.release_typing("c", "dash")


def test_a_replaced_prompt_keeps_its_events_together_until_it_settles():
    now = started_digest()
    for ident in ("0-1", "0-2"):
        events.append("pm", "prompt", child="c", action="opened", prompt_id=ident, prompt_type="plan")
    events.append("pm", "prompt", child="c", action="ended", prompt_id="0-1", prompt_type="plan", labels={})
    assert messages.digest_due("pm", waiting={"c": ["plan"]}, now=now) is None


def test_a_child_ending_wakes_the_pm_unless_it_reported_done_or_the_pm_ended_it():
    now = started_digest()
    events.append("pm", "child_ended", child="lost")
    assert messages.digest_due("pm", now=now)[1]
    events.append("pm", "child_ended", child="killed", by="pm")
    assert not messages.digest_due("pm", now=now + 60)[1]
    events.append("pm", "child_done", child="fin")
    events.append("pm", "child_ended", child="fin", by="user")
    assert not messages.digest_due("pm", now=now + 120)[1]
    events.append("pm", "child_ended", child="fin", by="user")  # a reused name that never reported
    assert messages.digest_due("pm", now=now + 180)[1]


def test_a_prompt_reported_during_typing_wakes_the_pm_once_typing_stops():
    now = started_digest()
    store.ensure_uid("c", create=True)
    events.append("pm", "prompt", child="c", action="opened", prompt_id="0-1", prompt_type="plan")
    store.take_typing("c", "dash")
    body, urgent, _, _ = messages.digest_due("pm", waiting={"c": ["plan"]}, now=now + 600)
    assert not urgent
    assert messages.digest_due("pm", waiting={"c": ["plan"]}, now=now + 601) is None  # still typing
    store.release_typing("c", "dash")
    assert messages.digest_due("pm", waiting={"c": ["plan"]}, now=now + 602)[:3] == ("c is still waiting on a plan approval", True, [{"child": "c", "type": "plan"}])
    assert messages.digest_due("pm", waiting={"c": ["plan"]}, now=now + 603) is None


def test_an_unreachable_childs_prompt_does_not_block_other_events_past_waiting_after():
    now = started_digest()
    events.append("pm", "prompt", child="r", action="opened", prompt_id="0-1", prompt_type="plan")
    pr("c", "o/r#1", "merged")
    assert messages.digest_due("pm", waiting={}, now=now, unknown={"r"}) is None
    body, urgent, _, _ = messages.digest_due("pm", waiting={}, now=now + 600, unknown={"r"})
    assert body == "r is waiting on a plan approval · c: o/r#1 merged" and urgent


def test_replaced_prompts_cannot_hold_a_child_and_what_follows_it_forever():
    started_digest()
    t0 = time.time() + 1
    cap = 2 * messages.waiting_after()

    def prompt(action, ident, at):
        events.append("pm", "prompt", child="c", action=action, prompt_id=ident, prompt_type="plan", labels={}, at=at)
    prompt("opened", "0-1", t0)
    events.append("pm", "child_ended", child="d", at=t0 + 5)
    prompt("ended", "0-1", t0 + 100)
    prompt("opened", "0-2", t0 + 250)
    prompt("ended", "0-2", t0 + 400)
    prompt("opened", "0-3", t0 + cap - 50)  # the newest is still younger than waiting_after at the cap
    assert messages.digest_due("pm", waiting={"c": ["plan"]}, now=t0 + cap - 1) is None
    body, urgent, _, _ = messages.digest_due("pm", waiting={"c": ["plan"]}, now=t0 + cap + 1)
    assert urgent and "d ended" in body


def test_a_held_first_batch_keeps_its_cursor_across_a_restart():
    events.append("pm", "child_ended", child="early")  # not yet due
    events.append("pm", "prompt", child="c", action="opened", prompt_id="0-1", prompt_type="plan")
    t0 = time.time()
    assert messages.digest_due("pm", waiting={"c": ["plan"]}, now=t0, since=t0 - 1) is None
    assert messages._digest_cursor("pm")[0] == t0 - 1


def test_the_digest_cursor_can_be_started_for_a_pm_with_no_children():
    os.makedirs(store.session_dir("pm"), exist_ok=True)
    assert not messages.has_digest("pm")
    messages.start_digest("pm", 5.0)
    assert messages.has_digest("pm") and messages._digest_cursor("pm")[0] == 5.0
    messages.start_digest("pm", 9.0)
    assert messages._digest_cursor("pm")[0] == 5.0


def test_done_evidence_matches_the_childs_uid_not_just_its_name():
    now = started_digest()
    events.append("pm", "child_done", child="fin", child_uid="old")
    events.append("pm", "child_ended", child="fin", child_uid="new", by="user")  # a different incarnation
    assert messages.digest_due("pm", now=now)[1]
    events.append("pm", "child_done", child="fin", child_uid="new")
    events.append("pm", "child_ended", child="fin", child_uid="new", by="user")
    assert not messages.digest_due("pm", now=now + 60)[1]


def test_a_held_child_is_not_listed_by_the_waiting_fallback():
    started_digest()
    events.append("pm", "child_ended", child="gone")
    events.append("pm", "prompt", child="c", action="opened", prompt_id="0-1", prompt_type="plan")
    messages.deliver("pm", {"session": "c"}, None, "question", "hi")
    body, urgent, _, _ = messages.digest_due("pm", waiting={"c": ["plan"]}, now=time.time() + 40)
    assert body == "gone ended"


def test_a_prompt_only_digest_names_the_prompts_that_made_it_urgent():
    now = started_digest()
    events.append("pm", "prompt", child="c", action="opened", prompt_id="0-1", prompt_type="plan")
    _, urgent, watch, _ = messages.digest_due("pm", waiting={"c": ["plan"]}, now=now + 600)
    assert urgent and watch == [{"child": "c", "type": "plan", "prompt_id": "0-1"}]


def test_a_digest_urgent_for_another_reason_has_nothing_to_drop():
    now = started_digest()
    events.append("pm", "prompt", child="c", action="opened", prompt_id="0-1", prompt_type="plan")
    pr("c", "o/r#1", "merged")
    _, urgent, watch, _ = messages.digest_due("pm", waiting={"c": ["plan"]}, now=now + 600)
    assert urgent and watch == []


def test_nudge_drops_a_digest_whose_prompts_are_no_longer_pending():
    os.makedirs(store.session_dir("pm"), exist_ok=True)
    ident = messages.deliver("pm", {"session": "devbox"}, None, "update", "c is waiting on a plan approval",
                             urgent=True, watch=[{"child": "c", "type": "plan"}])
    typed = []
    status = {"agents": [{"pane": "1", "state": "idle"}]}
    now = time.time() + 600
    messages.nudge_due("pm", lambda: status, lambda *a: typed.append(a), now=now, still_needed=lambda w: "gone")
    time.sleep(0.1)
    assert typed == [] and messages.pending("pm", None)[0]["nudged_at"]
    other = messages.deliver("pm", {"session": "devbox"}, None, "update", "again", urgent=True,
                             watch=[{"child": "c", "type": "plan"}])
    messages.nudge_due("pm", lambda: status, lambda *a: typed.append(a), now=now + 100, still_needed=lambda w: "needed")
    time.sleep(0.1)
    assert len(typed) == 1 and ident != other


def test_a_digest_watch_names_the_prompt_ids():
    now = started_digest()
    events.append("pm", "prompt", child="c", action="opened", prompt_id="0-7", prompt_type="plan")
    _, _, watch, _ = messages.digest_due("pm", waiting={"c": ["plan"]}, now=now + 600)
    assert watch == [{"child": "c", "type": "plan", "prompt_id": "0-7"}]


def test_nudge_defers_while_the_user_types_and_dropped_digests_do_not_count_towards_the_deadline():
    os.makedirs(store.session_dir("pm"), exist_ok=True)
    now = time.time()
    watch = [{"child": "c", "type": "plan"}]
    stale = messages.deliver("pm", {"session": "devbox"}, None, "update", "old", urgent=True, watch=watch)
    waiting = messages.deliver("pm", {"session": "devbox"}, None, "update", "later", urgent=True, watch=watch)
    typed = []
    status = {"agents": [{"pane": "1", "state": "idle"}]}
    messages.nudge_due("pm", lambda: status, lambda *a: typed.append(a), now=now + 100, still_needed=lambda w: "typing")
    time.sleep(0.1)
    assert typed == [] and not any(m["nudged_at"] for m in messages.inbox("pm"))  # the nudge is kept for later
    messages.nudge_due("pm", lambda: status, lambda *a: typed.append(a), now=now + 100, still_needed=lambda w: "gone")
    time.sleep(0.1)
    assert typed == [] and all(m["nudged_at"] for m in messages.inbox("pm")) and stale != waiting


def test_a_watched_prompt_is_matched_by_id_and_unknown_children_still_need_the_pm():
    from devbox.runtime import runtime
    for name in ("c", "u"):
        store.ensure_uid(name, create=True)
    rt = runtime.Runtime.__new__(runtime.Runtime)
    rt.hub = type("Hub", (), {"nodes": {"c": {"state": "waiting", "prompts": [{"id": "0-2", "type": "plan"}]},
                                         "u": {"state": "unavailable", "prompts": []}}})()
    assert rt._digest_prompts_pending([{"child": "c", "type": "plan", "prompt_id": "0-1"}]) == "gone"  # replaced
    assert rt._digest_prompts_pending([{"child": "c", "type": "plan", "prompt_id": "0-2"}]) == "needed"
    assert rt._digest_prompts_pending([{"child": "u", "type": "plan", "prompt_id": "0-1"}]) == "needed"
    store.take_typing("c", "dash")
    assert rt._digest_prompts_pending([{"child": "c", "type": "plan", "prompt_id": "0-2"}]) == "typing"
    assert rt._digest_prompts_pending([{"child": "c", "type": "plan", "prompt_id": "0-9"}]) == "gone"
    store.take_typing("u", "dash")
    assert rt._digest_prompts_pending([{"child": "u", "type": "plan", "prompt_id": "0-1"}]) == "typing"


def test_digest_names_a_child_whose_context_crossed_the_high_level_without_waking_the_pm():
    lines, urgent, watch = messages._digest_lines([{"type": "context_high", "at": 1, "child": "ui-1", "pct": 84}], {}, {}, "pm")
    assert lines == ["ui-1: context is 84% of the window and each turn is getting costly; it can hand off to a new session at its next milestone"]
    assert urgent is False and watch == []
    assert "context_high" in messages.DIGEST_TYPES


def test_stuck_events_in_the_digest():
    opened = {"type": "stuck", "at": 1000, "child": "ui-1", "action": "opened", "state": "U", "command": "ls /mnt", "since": 400}
    cleared = {"type": "stuck", "at": 1100, "child": "ui-1", "action": "cleared"}
    lines, urgent, _ = messages._digest_lines([opened], {}, {}, "pm")
    assert urgent and lines == ["ui-1 looks stuck: ls /mnt in an uninterruptible wait (U) for 10+ min; it cannot be interrupted, "
                                "check the mount or device it is waiting on"]
    assert messages._digest_lines([opened, cleared], {}, {}, "pm") == ([], False, [])  # both within one batch
    lines, urgent, _ = messages._digest_lines([cleared], {}, {}, "pm")
    assert lines == ["ui-1 is no longer stuck"] and not urgent


def test_the_old_digest_ignores_the_wake_filters_own_events():
    now = started_digest()
    events.append("pm", "stalled", child="a", action="opened", reason="working", since=1)
    events.append("pm", "ci_gave_up", child="b", ref="o/r#1", since=1)
    events.append("pm", "child_done", child="c")
    events.append("pm", "child_started", child="d", child_uid="u-d")
    events.append("pm", "child_finished", child="e", child_uid="u-e", ref="o/r#2", url="u", title="t", sha="abc")
    assert messages.digest_due("pm", now=now) is None


def test_the_old_digest_keeps_its_pr_wording_and_lines_beside_a_finished_report():
    now = started_digest()
    pr("e", "o/r#2", "ready", frm="draft")
    events.append("pm", "child_finished", child="e", child_uid="u-e", ref="o/r#2", url="u", title="t", sha="abc")
    assert messages.digest_due("pm", now=now)[0] == "e: o/r#2 is ready for review"
