"""The history index of ended sessions: entries from kills and from archive folders, and the grouped query."""
import json
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.store import devbox_store as store
from devbox.store import history

DAY = 86400
NOW = 1_800_000_000
EPIC = {"provider": "github", "key": "acme/web#120", "title": "Web dashboard", "url": "https://github.com/acme/web/issues/120"}


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("DEVBOX_STATE_DIR", str(tmp_path))
    return tmp_path


def ended(name, uid, ended_at, kind="worker", parent_uid="", work_item=None, prs=(), started_at=None):
    meta = {"uid": uid, "parent": "", "parent_uid": parent_uid}
    archive = "%s-%d" % (name, int(ended_at * 1e9))
    return history.entry(archive, name, meta, work_item or {}, list(prs), kind == "pm",
                         started_at if started_at is not None else ended_at - 3600, ended_at)


def child_of_epic(key="acme/web#212", title="Rate-limit login"):
    return {"provider": "github", "key": key, "title": title, "state": "closed", "parent": EPIC}


def archive_folder(name, ns, meta=None, events=()):
    folder = Path(history.archive_dir()) / ("%s-%d" % (name, ns))
    folder.mkdir(parents=True)
    (folder / "meta.json").write_text(json.dumps({**store.META_DEFAULTS, **(meta or {})}))
    (folder / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    return folder


def test_record_once_per_archive_and_query_by_range():
    assert history.record(ended("old", "u-old", NOW - 20 * DAY))
    assert history.record(ended("new", "u-new", NOW - DAY))
    assert not history.record(ended("new", "u-new", NOW - DAY))  # the same archive again
    names = lambda r: [s["name"] for e in r["epics"] for g in e["pms"] for s in g["sessions"]]
    assert names(history.query("7d", now=NOW)) == ["new"]
    assert names(history.query("30d", now=NOW)) == ["new", "old"]
    assert history.query("all", now=NOW)["total"] == 2
    with pytest.raises(ValueError):
        history.query("1y")


def test_search_matches_name_work_item_epic_and_pr():
    history.record(ended("api-auth", "u1", NOW - 60, work_item=child_of_epic(), prs=[{"ref": "acme/web#231", "lifecycle": "merged"}]))
    history.record(ended("docs-pass", "u2", NOW - 30, work_item={"provider": "github", "key": "acme/web#205", "title": "Docs"}))
    found = lambda **kw: sorted(s["name"] for e in history.query("all", now=NOW, **kw)["epics"] for g in e["pms"] for s in g["sessions"])
    assert found(q="AUTH") == ["api-auth"]
    assert found(q="rate-limit") == ["api-auth"]
    assert found(q="acme/web#231") == ["api-auth"]
    assert found(q="dashboard") == ["api-auth"]  # the epic's title
    assert found(epic="ACME/web#120") == ["api-auth"]
    assert found(q="nothing") == []
    [entry] = [s for e in history.query("all", q="auth", now=NOW)["epics"] for g in e["pms"] for s in g["sessions"]]
    assert entry["prs"] == [{"ref": "acme/web#231", "state": "merged"}] and entry["epic"] == EPIC


def test_grouped_by_epic_then_pm_with_a_live_pm_named():
    history.record(ended("pm-web", "pm1", NOW - 100, kind="pm", work_item={**EPIC, "state": "open"}))
    history.record(ended("api-auth", "c1", NOW - 200, parent_uid="pm1", work_item=child_of_epic()))
    history.record(ended("ui-chips", "c2", NOW - 50, parent_uid="pm-live", work_item=child_of_epic("acme/web#214")))
    history.record(ended("scratch", "c3", NOW - 10))
    result = history.query("all", live={"pm-live": "pm-web-2"}, now=NOW)
    assert [e["epic"] and e["epic"]["key"] for e in result["epics"]] == ["acme/web#120", None]  # no epic goes last
    lanes = result["epics"][0]["pms"]
    assert [(g["pm"]["name"], [s["name"] for s in g["sessions"]]) for g in lanes] == [
        ("pm-web-2", ["ui-chips"]), ("pm-web", ["api-auth"])]
    assert lanes[0]["pm"] == {"uid": "pm-live", "name": "pm-web-2", "live": True}
    assert lanes[1]["pm"]["uid"] == "pm1"
    assert result["epics"][1]["pms"] == [{"pm": None, "sessions": [result["epics"][1]["pms"][0]["sessions"][0]]}]


def test_a_session_others_name_as_parent_is_a_pm_heading_its_epic():
    history.record(ended("pm-web", "pm1", NOW - 100, work_item=EPIC))  # its children were re-homed before the kill
    history.record(ended("api-auth", "c1", NOW - 200, parent_uid="pm1", work_item=child_of_epic()))
    [epic] = history.query("all", now=NOW)["epics"]
    [lane] = epic["pms"]
    assert (lane["pm"]["name"], lane["pm"]["kind"], epic["epic"]["key"]) == ("pm-web", "pm", "acme/web#120")
    assert [s["name"] for s in lane["sessions"]] == ["api-auth"]


def test_predecessor_from_a_succession(state):
    store.ensure_uid("pm-web", create=True)
    store.ensure_uid("pm-web-2", create=True)
    hop = store.record_succession("pm-web", "pm-web-2")
    history.record(ended("pm-web", hop["from_uid"], NOW - 500, kind="pm"))
    history.record(ended("pm-web-2", hop["to_uid"], NOW - 100, kind="pm", started_at=NOW - 600))
    pms = {g["pm"]["name"]: g["pm"] for e in history.query("all", now=NOW)["epics"] for g in e["pms"]}
    assert pms["pm-web-2"]["predecessor"] == hop["from_uid"]
    assert pms["pm-web"]["predecessor"] is None


def test_predecessor_is_an_earlier_pm_on_the_same_epic():
    history.record(ended("pm-a", "a", NOW - 900, kind="pm", work_item=EPIC, started_at=NOW - 2000))
    history.record(ended("pm-b", "b", NOW - 500, kind="pm", work_item=EPIC, started_at=NOW - 800))
    history.record(ended("pm-c", "c", NOW - 100, kind="pm", work_item=EPIC, started_at=NOW - 400))
    history.record(ended("pm-x", "x", NOW - 450, kind="pm", work_item={"provider": "github", "key": "acme/web#9"},
                         started_at=NOW - 3000))
    pms = {g["pm"]["name"]: g["pm"]["predecessor"] for e in history.query("all", now=NOW)["epics"] for g in e["pms"]}
    assert pms == {"pm-a": None, "pm-b": "a", "pm-c": "b", "pm-x": None}


def test_rebuild_from_archives_is_idempotent_and_skips_shells():
    ns = time.time_ns() - 10 * 10**9
    archive_folder("pm-web", ns, {"uid": "pm1", "work_item": EPIC},
                   [{"at": 100.0, "type": "child_ended", "child": "kid"},
                    {"at": 120.0, "type": "pr", "ref": "acme/web#5", "to": "merged", "child": "kid"}])
    archive_folder("kid", ns + 1, {"uid": "k1", "parent": "pm-web", "parent_uid": "pm1", "prs": ["acme/web#5"]},
                   [{"at": 90.0, "type": "pr", "ref": "acme/web#5", "from": None, "to": "ready"},
                    {"at": 110.0, "type": "pr", "ref": "acme/web#5", "from": "ready", "to": "merged"}])
    archive_folder("pm-web-sh", ns + 2, {"kind": "shell"})
    (Path(history.archive_dir()) / "not-a-session").mkdir()
    assert history.rebuild() == 2
    first = Path(history._path()).read_text()
    assert history.rebuild() == 0
    assert Path(history._path()).read_text() == first
    by_name = {e["name"]: e for e in history.entries()}
    assert set(by_name) == {"pm-web", "kid"}
    assert (by_name["pm-web"]["kind"], by_name["pm-web"]["prs"], by_name["pm-web"]["epic"]["key"]) == ("pm", [], "acme/web#120")
    kid = by_name["kid"]
    assert (kid["kind"], kid["parent_uid"], kid["started_at"], kid["prs"]) == ("worker", "pm1", 90.0, [{"ref": "acme/web#5", "state": "merged"}])
    assert kid["ended_at"] == pytest.approx((ns + 1) / 1e9)


def test_rebuild_leaves_folders_archived_after_it_started_to_their_kill():
    archive_folder("late", time.time_ns() + 10**12, {"uid": "l1"})
    assert history.rebuild() == 0


def test_the_index_keeps_the_newest_entries(monkeypatch):
    monkeypatch.setattr(history, "MAX_ENTRIES", 3)
    for i in range(5):
        history.record(ended("s%d" % i, "u%d" % i, NOW - 100 + i))
    assert [e["name"] for e in history.entries()] == ["s2", "s3", "s4"]


def test_results_are_capped_newest_first(monkeypatch):
    monkeypatch.setattr(history, "MAX_RESULTS", 2)
    for i in range(4):
        history.record(ended("s%d" % i, "u%d" % i, NOW - 100 + i))
    result = history.query("all", now=NOW)
    assert (result["total"], result["truncated"]) == (4, True)
    assert [s["name"] for s in result["epics"][0]["pms"][0]["sessions"]] == ["s3", "s2"]


def test_a_torn_line_is_skipped():
    history.record(ended("one", "u1", NOW - 10))
    with open(history._path(), "a") as f:
        f.write('{"archive": "two-1", "na')
    assert [e["name"] for e in history.entries()] == ["one"]
    assert not os.path.exists(history.archive_dir())  # nothing here reads or makes the archive
