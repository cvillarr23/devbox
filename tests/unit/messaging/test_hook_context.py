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
    assert hook_context.context_notice("pm", transcript(tmp_path, 100_000)) is None  # 50%
    warn = hook_context.context_notice("pm", transcript(tmp_path, 130_000))  # 65%
    assert "65%" in warn and "handing off" in warn
    assert hook_context.context_notice("pm", transcript(tmp_path, 140_000)) is None  # still warn
    high = hook_context.context_notice("pm", transcript(tmp_path, 170_000))  # 85%
    assert "devbox succeed" in high
    assert hook_context.context_notice("pm", transcript(tmp_path, 180_000)) is None  # still high


def test_a_worker_gets_no_notice_and_a_new_parent_does(tmp_path):
    assert hook_context.context_notice("worker-1", transcript(tmp_path, 170_000)) is None  # no children
    store.update_meta("worker-2", {"parent": "worker-1:0"})
    assert "devbox succeed" in hook_context.context_notice("worker-1", transcript(tmp_path, 175_000))


def test_the_mirror_carries_whether_the_session_is_a_pm(tmp_path):
    assert hook_context.mirror_for("pm")["is_pm"] is True
    assert hook_context.mirror_for("worker-1")["is_pm"] is False
    hook_context.write_mirror("worker-1", {**hook_context.mirror_for("pm"), "is_pm": False})
    assert hook_context.context_notice("worker-1", transcript(tmp_path, 170_000)) is None


def test_going_straight_to_high_sends_one_notice(tmp_path):
    assert "devbox succeed" in hook_context.context_notice("pm", transcript(tmp_path, 170_000))
    assert hook_context.context_notice("pm", transcript(tmp_path, 175_000)) is None


def test_dropping_below_warn_rearms_both_levels(tmp_path):
    assert hook_context.context_notice("pm", transcript(tmp_path, 170_000))
    assert hook_context.context_notice("pm", transcript(tmp_path, 20_000)) is None  # after a compaction
    assert hook_context.context_notice("pm", transcript(tmp_path, 130_000))
    assert hook_context.context_notice("pm", transcript(tmp_path, 170_000))


def test_falling_from_high_to_warn_does_not_repeat_the_warning(tmp_path):
    hook_context.context_notice("pm", transcript(tmp_path, 170_000))
    assert hook_context.context_notice("pm", transcript(tmp_path, 130_000)) is None
    assert hook_context.context_notice("pm", transcript(tmp_path, 170_000))  # crossing high again is news


def test_thresholds_come_from_the_settings(tmp_path, state):
    (state / "config.toml").write_text("[sessions]\ncontext_warn = 30\ncontext_high = 40\n")
    assert hook_context.context_notice("pm", transcript(tmp_path, 70_000))  # 35%


def test_notice_can_be_switched_off(tmp_path, state):
    (state / "config.toml").write_text("[hooks]\ncontext_notice = false\n")
    assert hook_context.context_notice("pm", transcript(tmp_path, 170_000)) is None


def test_missing_transcript_is_silent(tmp_path):
    assert hook_context.context_notice("pm", None) is None
    assert hook_context.context_notice("pm", str(tmp_path / "none.jsonl")) is None


def test_a_one_million_token_launch_model_is_not_warned_at_sixteen_percent(tmp_path):
    from devbox.store import devbox_store
    path = transcript(tmp_path, 160_000)
    devbox_store._atomic_write(store.session_dir("pm") + "/resume.json", json.dumps({"agent": "claude", "session_id": "s1", "model": "claude-opus-4-7[1m]"}))
    assert hook_context.context_notice("pm", path) is None  # 16% of 1M


def test_the_window_setting_overrides_the_detected_window(tmp_path, state):
    (state / "config.toml").write_text('[sessions]\ncontext_window = "1000000"\n')
    assert hook_context.context_notice("pm", transcript(tmp_path, 170_000)) is None
    (state / "config.toml").write_text('[sessions]\ncontext_window = "100000"\n')
    assert "devbox succeed" in hook_context.context_notice("pm", transcript(tmp_path, 90_000))


def test_the_notice_does_not_parse_the_whole_transcript(tmp_path, monkeypatch):
    monkeypatch.setattr(hook_context.usage, "summarize", lambda path: (_ for _ in ()).throw(AssertionError("full parse")))
    assert hook_context.context_notice("pm", transcript(tmp_path, 130_000))
