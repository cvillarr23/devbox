"""The PM wake filter: only decisions wake a PM at once, finished children roll up into one wake, and
what can wait is timed against the PM's prompt cache. test_messages.py pins the old digest, which
`[messages] wake_filter = false` restores."""
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.messaging import messages
from devbox.store import devbox_store as store
from devbox.store import events


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("DEVBOX_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("DEVBOX_CONFIG", str(tmp_path / "config.toml"))
    return tmp_path


T0 = 1_000_000.0  # a fixed clock: every event below is stamped relative to it


@pytest.fixture
def pm():
    os.makedirs(store.session_dir("pm"), exist_ok=True)
    store.update_meta("kid", {"parent": "pm"})
    messages._set_digest_cursor("pm", T0 - 1, None)
    return "pm"


def due(at, waiting=None, cache=None, unknown=()):
    return messages.digest_due("pm", waiting=waiting, now=at, since=T0 - 1, unknown=unknown, cache=cache)


def done(child, at):
    events.append("pm", "child_done", child=child, child_uid="u-" + child, at=at)


def pr(child, ref, to, at, frm="ready", **fields):
    events.append("pm", "pr", child=child, ref=ref, url="u", title="t", at=at, **{"from": frm, "to": to}, **fields)


def cold(at):
    return {"last_at": at - 3600, "ttl": 300}


def test_done_no_longer_wakes_a_pm_by_itself(pm):
    messages.deliver("pm", {"session": "kid"}, None, "done", "finished #12")
    assert messages.inbox("pm")[-1]["urgent"] is False
    messages.deliver("pm", {"session": "kid"}, None, "question", "which table?")
    assert messages.inbox("pm")[-1]["urgent"] is True  # a question still wakes it at once


@pytest.mark.parametrize("record, waiting", [
    ({"type": "prompt", "child": "c", "action": "opened", "prompt_id": "0-1", "prompt_type": "plan"}, {"c": ["plan"]}),
    ({"type": "stuck", "child": "c", "action": "opened", "state": "D", "command": "ls", "since": T0 - 900}, None),
    ({"type": "child_ended", "child": "c"}, None),
    ({"type": "pr_merge", "child": "c", "ref": "o/r#1", "result": "refused", "summary": "merge refused: protected"}, None),
    ({"type": "stalled", "child": "c", "action": "opened", "reason": "working", "since": T0 - 1200}, None),
    ({"type": "stalled", "child": "c", "action": "opened", "reason": "draft_idle", "since": T0 - 1800}, None),
    ({"type": "ci_gave_up", "child": "c", "ref": "o/r#1", "since": T0 - 600}, None),
])
def test_each_decision_wakes_the_pm(pm, record, waiting):
    events.append("pm", record.pop("type"), at=T0, **record)
    body, urgent, _, _ = due(T0 + 400, waiting)
    assert urgent and body.startswith("needs you: c")


@pytest.mark.parametrize("record", [
    {"type": "pr", "child": "c", "ref": "o/r#1", "from": None, "to": "draft"},
    {"type": "pr", "child": "c", "ref": "o/r#1", "from": "draft", "to": "ready"},
    {"type": "pr", "child": "c", "ref": "o/r#1", "from": "ready", "to": "approved"},
    {"type": "pr", "child": "c", "ref": "o/r#1", "from": "merge_ready", "to": "merged"},
    {"type": "pr", "child": "c", "ref": "o/r#1", "from": "ready", "to": "checks_failed"},  # the child is on it
    {"type": "stalled", "child": "c", "action": "cleared", "reason": "working", "since": T0 - 1200},
    {"type": "pr_merge", "child": "c", "ref": "o/r#1", "result": "merged", "summary": "merged by the merge policy"},
    {"type": "pr_merge", "child": "c", "ref": "o/r#1", "result": "enabled", "summary": "auto-merge enabled"},
    {"type": "membership", "child": "c", "action": "adopt"},
    {"type": "context_high", "child": "c", "pct": 84},
    {"type": "child_ended", "child": "c", "by": "pm"},
    {"type": "stuck", "child": "c", "action": "cleared"},
])
def test_quiet_events_never_wake_the_pm(pm, record):
    events.append("pm", record.pop("type"), at=T0, **record)
    assert due(T0 + 7200) is None
    assert due(T0 + 7200, cache=cold(T0 + 7200)) is None


def test_quiet_events_ride_along_in_the_next_wake(pm):
    pr("a", "o/r#1", "ready", T0, frm="draft")
    events.append("pm", "context_high", child="b", pct=84, at=T0 + 1)
    assert due(T0 + 600) is None
    events.append("pm", "child_ended", child="lost", at=T0 + 600)
    body, urgent, _, _ = due(T0 + 700)
    assert urgent
    assert body == "needs you: lost ended · quiet since last wake: a marked o/r#1 ready; b: context is 84% of the window"


def test_three_dones_within_rollup_after_make_one_wake(pm):
    for i, child in enumerate(("a", "b", "c")):
        done(child, T0 + 60 * i)
    assert due(T0 + 120 + messages.rollup_after() - 1) is None
    body, urgent, watch, _ = due(T0 + 120 + messages.rollup_after())
    assert body == "finished: a, b, c (rolled up over 5 min)" and urgent and watch == []
    assert due(T0 + 2000) is None  # each done is reported once


def test_a_rolled_up_wake_names_its_children_and_the_done_messages_it_folds_in(pm):
    events.append("pm", "child_done", child="a", child_uid="u-a", message_id=7, at=T0)
    events.append("pm", "child_done", child="b", child_uid="u-b", message_id=3, at=T0 + 30)
    *_, fields = due(T0 + 30 + messages.rollup_after())
    assert fields == {"refs": {"children": ["a", "b"]}, "rollup": [3, 7]}


def test_rollup_max_caps_a_stream_of_dones(pm):
    for i in range(8):
        done("c%d" % i, T0 + 120 * i)  # each within rollup_after of the one before
    body, _, _, _ = due(T0 + messages.rollup_max())
    assert body.startswith("finished: c0, c1, c2, c3, c4, c5, c6, c7")


def test_a_decision_flushes_a_pending_rollup(pm):
    done("a", T0)
    events.append("pm", "child_ended", child="lost", at=T0 + 10)
    body, urgent, _, _ = due(T0 + 60)
    assert body == "needs you: lost ended · finished: a (rolled up over 1 min)" and urgent


def test_a_warm_pm_gets_its_rollup_before_its_cache_expires(pm):
    cache = {"last_at": T0 - 150, "ttl": 300}  # the cache expires at T0 + 150
    done("a", T0)
    deadline = T0 + 150 - 60 - messages.nudge_after() - messages.batch_window()
    assert deadline < T0 + messages.rollup_after()
    assert due(deadline - 1, cache=cache) is None
    assert due(deadline, cache=cache)[0].startswith("finished: a")


def test_a_cold_pm_holds_what_can_wait_but_a_prompt_wakes_it_at_once(pm):
    done("a", T0)
    pr("b", "o/r#2", "merge_ready", T0 + 5)
    assert due(T0 + messages.rollup_max() + 1, cache=cold(T0)) is None  # past the rollup: held for the cold cache
    body, _, _, _ = due(T0 + messages.cold_hold(), cache=cold(T0))
    assert body == "needs you: b: o/r#2 is merge-ready · finished: a (rolled up over 30 min)"
    done("c", T0 + 2000)
    events.append("pm", "prompt", child="d", action="opened", prompt_id="0-1", prompt_type="plan", at=T0 + 2001)
    body, urgent, _, _ = due(T0 + 2001 + messages.waiting_after(), {"d": ["plan"]}, cache=cold(T0))
    assert urgent and body == "needs you: d is waiting on a plan approval · finished: c (rolled up over 5 min)"


def test_a_pm_without_cache_data_uses_the_rollup_timers(pm):
    done("a", T0)
    assert due(T0 + messages.rollup_after(), cache=None)[0].startswith("finished: a")


def test_merge_ready_waits_only_while_the_merge_policy_is_off(pm):
    pr("b", "o/r#2", "merge_ready", T0)
    assert due(T0 + messages.rollup_after())[0] == "needs you: b: o/r#2 is merge-ready"
    store.update_meta("pm", {"merge_policy": "merge-when-ready"})
    pr("b", "o/r#3", "merge_ready", T0 + 500)
    assert due(T0 + 5000) is None  # devbox merges it: nothing for the PM to decide


def test_merge_ready_waits_for_the_pms_ok_until_one_covers_the_head(pm):
    store.update_meta("pm", {"merge_policy": "merge-on-pm-ok"})
    pr("b", "o/r#2", "merge_ready", T0, sha="a1b2c3d4e5", ok=False)
    assert due(T0 + messages.rollup_after())[0] == "needs you: b: o/r#2 is merge-ready at a1b2c3d, waiting for your OK"
    pr("b", "o/r#3", "merge_ready", T0 + 500, sha="a1b2c3d4e5", ok=True)
    assert due(T0 + 5000) is None


def test_the_item_waiting_for_an_ok_says_when_github_can_merge_without_it(pm):
    store.update_meta("pm", {"merge_policy": "merge-on-pm-ok"})
    pr("b", "o/r#2", "merge_ready", T0, sha="a1b2c3d4e5", ok=False, auto_merge=True)
    assert due(T0 + messages.rollup_after())[0].endswith("waiting for your OK (GitHub auto-merge is on, so it can merge without it)")


def test_a_done_the_pm_has_already_read_does_not_wake_it(pm):
    ident = messages.deliver("pm", {"session": "a"}, None, "done", "finished")
    events.append("pm", "child_done", child="a", child_uid="u-a", message_id=ident, at=T0)
    messages.ack("pm", ids=[ident])
    assert due(T0 + 2000) is None


def test_a_done_override_keeps_dones_out_of_the_rollup(pm, state):
    (state / "config.toml").write_text('[messages]\nnudge = ["question", "blocker", "done"]\n')
    assert messages.resolve_urgent("pm", "done") is True
    done("a", T0)
    assert due(T0 + 2000) is None  # the done message woke the PM itself


def test_a_wake_is_logged_with_the_events_that_caused_it(pm):
    done("a", T0)
    pr("b", "o/r#1", "ready", T0 + 1, frm="draft")
    events.append("pm", "child_ended", child="lost", at=T0 + 2)
    due(T0 + 60)
    [wake] = events.read("pm", "digest", 0)
    assert wake["woke"] is True
    assert wake["reasons"] == [{"type": "child_ended", "at": T0 + 2}, {"type": "child_done", "at": T0}]
    assert (wake["needs"], wake["finished"], wake["quiet"]) == (1, 1, 1)


def test_a_held_batch_is_read_again_only_when_it_can_be_due(pm, monkeypatch):
    done("a", T0)
    assert due(T0 + 10) is None
    reads = []
    real = events.read
    monkeypatch.setattr(events, "read", lambda *a, **k: reads.append(a) or real(*a, **k))
    assert due(T0 + 20) is None and reads == []  # nothing appended and the rollup is not due yet
    assert due(T0 + 25, cache={"last_at": T0 + 24, "ttl": 300}) is None and reads  # the PM's cache changed
    reads.clear()
    assert due(T0 + messages.rollup_after())[0].startswith("finished: a") and reads


def test_decision_lines_for_stalled_and_gave_up_children(pm):
    events.append("pm", "stalled", child="a", action="opened", reason="working", since=T0 - 1500, at=T0)
    events.append("pm", "stalled", child="b", action="opened", reason="draft_idle", since=T0 - 2000, at=T0)
    events.append("pm", "ci_gave_up", child="c", ref="o/r#3", since=T0 - 700, at=T0)
    body, _, _, _ = due(T0 + 60)
    assert body == ("needs you: a looks stalled: working with no hook event for 25+ min; "
                    "b looks stalled: idle for 33+ min with a draft PR and no done; "
                    "c: o/r#3 checks failed 11+ min ago and c has sat idle since without a push or a message")


def test_a_stall_that_ends_within_the_batch_says_nothing(pm):
    events.append("pm", "stalled", child="a", action="opened", reason="working", since=T0 - 1500, at=T0)
    events.append("pm", "stalled", child="a", action="cleared", reason="working", since=T0 - 1500, at=T0 + 5)
    assert due(T0 + 600) is None


# --- automatic child reports: devbox reports a child's PR, so the child sends no update or done ---


def finished(child, ref, at, sha="abc"):
    events.append("pm", "child_finished", child=child, child_uid="u-" + child, ref=ref,
                  url="https://github.com/o/r/pull/" + ref.rpartition("#")[2], title="t", sha=sha, at=at)


def test_a_finished_pr_rolls_up_with_its_link_like_a_done(pm):
    finished("a", "o/r#1", T0)
    done("b", T0 + 60)  # a child with no PR still reports with done
    assert due(T0 + 60 + messages.rollup_after() - 1) is None
    body, urgent, _, _ = due(T0 + 60 + messages.rollup_after())
    assert urgent and body == "finished: a o/r#1 https://github.com/o/r/pull/1, b (rolled up over 4 min)"


def test_started_and_opened_are_quiet_news_in_their_own_words(pm):
    events.append("pm", "child_started", child="a", child_uid="u-a", at=T0)
    pr("a", "o/r#1", "draft", T0 + 1, frm=None)
    pr("b", "o/r#2", "ready", T0 + 2, frm=None)
    assert due(T0 + 7200) is None and due(T0 + 7200, cache=cold(T0 + 7200)) is None
    events.append("pm", "child_ended", child="lost", at=T0 + 7200)
    body, _, _, _ = due(T0 + 7300)
    assert body == "needs you: lost ended · quiet since last wake: a started; a opened o/r#1 as a draft; b opened o/r#2"


def test_a_finished_pr_takes_the_place_of_its_pr_line_and_its_childs_done(pm):
    pr("a", "o/r#1", "ready", T0, frm="draft")
    finished("a", "o/r#1", T0)
    done("a", T0 + 30)  # an old habit: the finished line says it already
    body, _, _, _ = due(T0 + 30 + messages.rollup_after())
    assert body == "finished: a o/r#1 https://github.com/o/r/pull/1 (rolled up over 3 min)"


def test_a_pr_moving_on_after_it_finished_keeps_its_line(pm):
    finished("a", "o/r#1", T0)
    pr("a", "o/r#1", "merged", T0 + 10, frm="merge_ready")
    body, _, _, _ = due(T0 + 10 + messages.rollup_after())
    assert body == "finished: a o/r#1 https://github.com/o/r/pull/1 (rolled up over 3 min) · quiet since last wake: a: o/r#1 merged"


def test_a_child_that_ends_after_its_pr_finished_does_not_wake_the_pm(pm):
    finished("a", "o/r#1", T0)
    events.append("pm", "child_ended", child="a", child_uid="u-a", at=T0 + 10)
    assert due(T0 + 600)[0].startswith("finished: a o/r#1")  # the rollup, not an `ended` decision
    events.append("pm", "child_ended", child="b", child_uid="u-b", at=T0 + 700)  # b reported nothing
    assert due(T0 + 800)[0] == "needs you: b ended"


def test_a_finished_report_of_a_reused_name_does_not_cover_the_new_session(pm):
    finished("a", "o/r#1", T0)
    due(T0 + 600)
    events.append("pm", "child_ended", child="a", child_uid="u-other", at=T0 + 700)
    assert due(T0 + 800)[0] == "needs you: a ended"
