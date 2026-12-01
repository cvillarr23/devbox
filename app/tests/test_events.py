import json
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import events
import devbox_store as store


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("DEVBOX_STATE_DIR", str(tmp_path))
    return tmp_path


def test_append_and_read_filter_by_type():
    events.append("a", "membership", actor="a", action="adopt", parent="pm")
    events.append("a", "child_ended", child="b")
    assert [e["type"] for e in events.read("a")] == ["membership", "child_ended"]
    assert events.read("a", "child_ended")[0]["child"] == "b"
    assert events.read("a", limit=1)[0]["type"] == "child_ended"
    assert events.read("nobody") == []


def test_text_is_capped():
    record = events.append("a", "user_action", text="é" * 5000)
    assert len(record["text"].encode()) <= events.MAX_TEXT


def test_rotation_keeps_one_previous_file(monkeypatch):
    monkeypatch.setattr(events, "MAX_BYTES", 500)
    for i in range(60):
        events.append("a", "child_ended", child="c%d" % i)
    live = Path(events._path("a"))
    assert live.stat().st_size < 500 + 100
    assert Path(str(live) + ".1").exists()
    assert not Path(str(live) + ".2").exists()
    seen = [e["child"] for e in events.read("a", limit=0)]
    assert seen[-1] == "c59" and seen == sorted(seen, key=lambda c: int(c[1:]))
    assert len(seen) < 60  # the oldest rotated out


def test_concurrent_appends_do_not_interleave():
    payload = "x" * 1500

    def work(n):
        for i in range(25):
            events.append("a", "user_action", text=payload, n=n, i=i)

    threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    lines = Path(events._path("a")).read_text().splitlines()
    assert len(lines) == 200
    assert all(json.loads(line)["text"] == payload for line in lines)


def test_kill_logs_child_ended_to_parent():
    import runtime
    store.update_meta("child", {"parent": "pm:2"})
    store.update_meta("pm", {})
    runtime.Runtime._log_child_ended("child")
    assert events.read("pm", "child_ended")[0]["child"] == "child"
