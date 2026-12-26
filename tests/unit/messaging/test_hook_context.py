import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.messaging import hook_context
from devbox.store import devbox_store as store


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("DEVBOX_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("DEVBOX_CONFIG", str(tmp_path / "config.toml"))
    store.ensure_uid("pm", create=True)
    store.update_meta("worker-1", {"parent": "pm:0"})  # a session with a child is a PM
    return tmp_path


def transcript(tmp_path, context):
    """A one-turn Claude transcript whose context is CONTEXT tokens (all cache reads)."""
    path = tmp_path / ("t%d.jsonl" % context)  # a new file each time, as summarize caches by path
    entry = {"type": "assistant", "timestamp": "2026-01-01T00:00:00Z", "requestId": "r",
             "message": {"id": "m", "model": "claude-sonnet-5-5",
                         "usage": {"input_tokens": 0, "output_tokens": 1, "cache_read_input_tokens": context}}}
    path.write_text(json.dumps(entry) + "\n")
    return str(path)


def test_notice_is_sent_once_per_level(tmp_path):
    assert hook_context.context_notice("pm", transcript(tmp_path, 100_000)) is None  # below 150K
    warn = hook_context.context_notice("pm", transcript(tmp_path, 160_000))  # 16% of the 1M window
    assert "160K tokens (16%" in warn and "hand" not in warn  # information only
    assert hook_context.context_notice("pm", transcript(tmp_path, 170_000)) is None  # still warn
    high = hook_context.context_notice("pm", transcript(tmp_path, 260_000))
    assert "devbox succeed" in high
    assert hook_context.context_notice("pm", transcript(tmp_path, 280_000)) is None  # still high


def test_the_high_notice_gives_the_cost_and_the_milestone_rule_not_an_order_to_hand_off_now(tmp_path):
    high = hook_context.context_notice("pm", transcript(tmp_path, 260_000))
    assert "about $0.03 per warm turn, $1.04 per cold wake" in high  # sonnet 5.5: read 0.10, 1h write 4.00 per M
    assert "Hand off with devbox succeed at the next milestone" in high
    assert "the current wave's PRs have merged and their children have ended" in high
    assert "Don't ask the user" in high
    assert "Finish the current step" not in high
    assert hook_context.context_notice("pm", transcript(tmp_path, 262_000)) is None  # once per crossing


def test_an_unpriced_model_shows_question_marks_for_the_cost(tmp_path):
    path = tmp_path / "t.jsonl"
    path.write_text(json.dumps({"type": "assistant", "timestamp": "2026-01-01T00:00:00Z", "requestId": "r",
                                "message": {"id": "m", "model": "mystery", "usage": {"input_tokens": 0, "output_tokens": 1,
                                                                                    "cache_read_input_tokens": 260_000}}}) + "\n")
    assert "about $? per warm turn, $? per cold wake" in hook_context.context_notice("pm", str(path))


def test_a_worker_gets_no_notice_and_a_new_parent_does(tmp_path):
    assert hook_context.context_notice("worker-1", transcript(tmp_path, 260_000)) is None  # no children
    store.update_meta("worker-2", {"parent": "worker-1:0"})
    assert "devbox succeed" in hook_context.context_notice("worker-1", transcript(tmp_path, 270_000))


def test_the_mirror_carries_whether_the_session_is_a_pm(tmp_path):
    assert hook_context.mirror_for("pm")["is_pm"] is True
    assert hook_context.mirror_for("worker-1")["is_pm"] is False
    hook_context.write_mirror("worker-1", {**hook_context.mirror_for("pm"), "is_pm": False})
    assert hook_context.context_notice("worker-1", transcript(tmp_path, 260_000)) is None


def test_going_straight_to_high_sends_one_notice(tmp_path):
    assert "devbox succeed" in hook_context.context_notice("pm", transcript(tmp_path, 260_000))
    assert hook_context.context_notice("pm", transcript(tmp_path, 270_000)) is None


def test_dropping_below_warn_rearms_both_levels(tmp_path):
    assert hook_context.context_notice("pm", transcript(tmp_path, 260_000))
    assert hook_context.context_notice("pm", transcript(tmp_path, 20_000)) is None  # after a compaction
    assert hook_context.context_notice("pm", transcript(tmp_path, 160_000))
    assert hook_context.context_notice("pm", transcript(tmp_path, 260_000))


def test_falling_from_high_to_warn_does_not_repeat_the_warning(tmp_path):
    hook_context.context_notice("pm", transcript(tmp_path, 260_000))
    assert hook_context.context_notice("pm", transcript(tmp_path, 160_000)) is None
    assert hook_context.context_notice("pm", transcript(tmp_path, 260_000))  # crossing high again is news


def test_a_287k_context_on_a_1m_model_is_high(tmp_path):
    # 28% of the window: the old percent levels stayed silent here until 600K.
    high = hook_context.context_notice("pm", transcript(tmp_path, 287_000))
    assert "287K tokens (28%" in high and "devbox succeed" in high


def test_a_context_near_200k_on_a_1m_model_is_warned(tmp_path):
    assert "200K tokens (20%" in hook_context.context_notice("pm", transcript(tmp_path, 200_000))


def test_thresholds_come_from_the_settings(tmp_path, state):
    (state / "config.toml").write_text("[sessions]\ncontext_warn_tokens = 30000\ncontext_high_tokens = 40000\n")
    assert hook_context.context_notice("pm", transcript(tmp_path, 35_000))
    assert "devbox succeed" in hook_context.context_notice("pm", transcript(tmp_path, 45_000))


def test_an_old_percent_setting_is_ignored(tmp_path, state):
    (state / "config.toml").write_text("[sessions]\ncontext_warn = 1\ncontext_high = 2\n")
    assert hook_context.context_notice("pm", transcript(tmp_path, 100_000)) is None
    assert hook_context.context_notice("pm", transcript(tmp_path, 160_000))


def test_notice_can_be_switched_off(tmp_path, state):
    (state / "config.toml").write_text("[hooks]\ncontext_notice = false\n")
    assert hook_context.context_notice("pm", transcript(tmp_path, 260_000)) is None


def test_missing_transcript_is_silent(tmp_path):
    assert hook_context.context_notice("pm", None) is None
    assert hook_context.context_notice("pm", str(tmp_path / "none.jsonl")) is None


def test_a_one_million_token_launch_model_shows_a_small_percent(tmp_path):
    from devbox.store import devbox_store
    path = transcript(tmp_path, 160_000)
    devbox_store._atomic_write(store.session_dir("pm") + "/resume.json", json.dumps({"agent": "claude", "session_id": "s1", "model": "claude-opus-4-7[1m]"}))
    assert "(16% of the window" in hook_context.context_notice("pm", path)  # still a warning: the level is in tokens


def test_the_window_setting_only_changes_the_displayed_percent(tmp_path, state):
    (state / "config.toml").write_text('[sessions]\ncontext_window = "400000"\n')
    assert "(40% of the window" in hook_context.context_notice("pm", transcript(tmp_path, 160_000))
    (state / "config.toml").write_text('[sessions]\ncontext_window = "100000"\ncontext_warn_tokens = 90000\ncontext_high_tokens = 120000\n')
    assert "devbox succeed" in hook_context.context_notice("pm", transcript(tmp_path, 160_000))


def test_the_notice_does_not_parse_the_whole_transcript(tmp_path, monkeypatch):
    monkeypatch.setattr(hook_context.usage, "summarize", lambda path: (_ for _ in ()).throw(AssertionError("full parse")))
    assert hook_context.context_notice("pm", transcript(tmp_path, 160_000))


def test_the_spawn_time_is_taken_once():
    assert hook_context.spawn_seconds("worker-1") is None  # never spawned here
    hook_context.mark_spawn("worker-1", 100.0)
    assert hook_context.spawn_seconds("worker-1", now=103.5) == 3.5
    assert hook_context.spawn_seconds("worker-1", now=200.0) is None  # a later SessionStart (resume, clear)
