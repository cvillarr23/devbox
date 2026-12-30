"""PR event watcher: ownership, dedupe and which message each event sends."""
import asyncio
import json
import re
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.store import devbox_store as store
from devbox.store import environments
from devbox.store import events
from devbox.store import work_items
from devbox.ci import pr_watcher
from devbox.messaging import messages
from devbox.runtime import runtime
from devbox.widgets import widgets


NOW = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 60))
EARLIER = "2000-01-01T00:00:00Z"


def session(name):
    return {"name": name, "port": 7690, "connection": "connected", "environment": "local",
            "target": {"type": "local"}, "cwd": "/", "started_at": 1}


def make_pr(body="", merged=False, merged_at=None, reviews=(), checks=(), sha="a1", created_at=EARLIER, **extra):
    nodes = [{"conclusion": c, "name": n, "__typename": "CheckRun"} for n, c in checks]
    return {"number": 5, "title": "T", "url": "https://github.com/o/r/pull/5", "body": body, **extra,
            "headRefName": "feat/x", "merged": merged, "state": "MERGED" if merged else "OPEN", "mergedAt": merged_at,
            "createdAt": created_at,
            "repository": {"nameWithOwner": "o/r"},
            "reviews": {"nodes": [{"id": i, "state": s, "author": {"login": "bob"}} for i, s in reviews]},
            "commits": {"nodes": [{"commit": {"oid": sha, "statusCheckRollup": {"state": "X", "contexts": {"nodes": nodes}}}}]}}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("DEVBOX_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DEVBOX_ENVIRONMENTS", str(tmp_path / "environments.yaml"))
    monkeypatch.setenv("DEVBOX_PUBLIC_URL", "https://d.example")
    rt = runtime.Runtime()
    for name in ("pm", "c1", "c10"):
        rt.sessions[name] = session(name)
    meta = Path(store.session_dir("c1")) / "meta.json"
    meta.parent.mkdir(parents=True)
    meta.write_text(json.dumps({"parent": "pm"}))
    sent, prs = [], []
    rt.releases = []
    monkeypatch.setattr(pr_watcher, "_released", {})

    async def route(rt_, sender, name, pane, kind, body, urgency=None, **_):
        sent.append((name, kind, body))

    async def fake_run(argv, data=None, timeout=20):
        if argv[:2] == ["gh", "api"] and argv[2].startswith("repos/"):
            if rt.releases is None:
                raise RuntimeError("gh: HTTP 502")
            return json.dumps(rt.releases).encode()
        if argv[0] == "gh":
            return json.dumps({"data": {"search": {"nodes": prs}}}).encode()
        raise RuntimeError("no git")

    monkeypatch.setattr(pr_watcher.message_router, "_route", route)
    monkeypatch.setattr(pr_watcher.message_router, "_primary_pane", lambda rt_, n: "0")
    monkeypatch.setattr(environments, "run", fake_run)
    return rt, sent, prs


def cycle(rt):
    asyncio.run(pr_watcher.cycle(rt))


def releases(rt):
    asyncio.run(pr_watcher.release_cycle(rt))


def test_merge_notifies_owner_once_and_logs_for_the_parent_digest(env):
    rt, sent, prs = env
    prs.append(make_pr(body="see https://d.example/view/c1", merged=True, merged_at=NOW))
    cycle(rt)
    cycle(rt)
    assert [(n, k) for n, k, _ in sent] == [("c1", "github")]  # the parent hears it in its digest
    assert "post-merge" in sent[0][2]
    [mine], [theirs] = events.read("c1", "pr"), events.read("pm", "pr")
    assert mine["to"] == theirs["to"] == "merged" and mine["ref"] == "o/r#5"
    assert theirs["child"] == "c1" and "child" not in mine


def pr_events(name):
    return [(e["from"], e["to"]) for e in events.read(name, "pr")]


def test_lifecycle_transitions_are_logged_once_each(env):
    rt, sent, prs = env
    body = "https://d.example/view/c1"
    prs.append(make_pr(body, isDraft=True, created_at=NOW))
    cycle(rt)
    cycle(rt)
    assert pr_events("pm") == [(None, "draft")]  # opened after the watcher started
    prs[:] = [make_pr(body, reviewDecision="REVIEW_REQUIRED", mergeable="MERGEABLE", created_at=NOW)]
    cycle(rt)
    prs[:] = [make_pr(body, reviewDecision="APPROVED", mergeable="MERGEABLE", created_at=NOW)]
    cycle(rt)
    cycle(rt)
    assert pr_events("pm") == [(None, "draft"), ("draft", "ready"), ("ready", "approved")]  # checks not green yet
    assert pr_events("c1") == pr_events("pm")


def test_the_owners_journal_keeps_one_pr_entry_that_follows_the_lifecycle(env):
    rt, sent, prs = env
    body = "https://d.example/view/c1"
    prs.append(make_pr(body, isDraft=True, created_at=NOW))
    cycle(rt)
    prs[:] = [make_pr(body, merged=True, merged_at=NOW, created_at=NOW)]
    cycle(rt)
    cycle(rt)
    [entry] = widgets.read("c1", "journal")["items"]
    assert (entry["type"], entry["pr"], entry["state"], entry["text"]) == ("pr", "o/r#5", "merged", "T")
    assert entry["link"] == "https://github.com/o/r/pull/5" and entry["v"] == 2
    assert entry["added_by"] == {"session": widgets.AUTO}
    assert widgets.read("pm", "journal")["items"] == []  # the parent reads it through its subtree


def release(tag, *numbers):
    return {"tag_name": tag, "html_url": "https://github.com/o/r/releases/tag/" + tag, "draft": False,
            "body": "Changes since the last: %d merged PRs.\n\n" % len(numbers)
                    + "".join("- Title (#%d)\n" % n for n in numbers)}


def test_a_release_listing_the_merged_pr_adds_one_release_entry_to_its_session(env):
    rt, sent, prs = env
    prs.append(make_pr("https://d.example/view/c1", merged=True, merged_at=NOW, created_at=NOW))
    cycle(rt)  # merged, no release yet
    releases(rt)
    assert [e["type"] for e in widgets.read("c1", "journal")["items"]] == ["pr"]
    rt.releases = [release("v1.1.0", 4, 5, 9)]
    releases(rt)
    releases(rt)
    cycle(rt)  # the next watcher pass stores the mark
    [pr_entry, entry] = widgets.read("c1", "journal")["items"]
    assert (entry["type"], entry["text"], entry["pr"]) == ("release", "v1.1.0", "o/r#5")
    assert entry["link"] == "https://github.com/o/r/releases/tag/v1.1.0"
    assert entry["added_by"] == {"session": widgets.AUTO}
    assert json.loads(pr_watcher._state_path().read_text())["o/r#5"]["released"] == "v1.1.0"


def test_a_newer_desktop_app_release_does_not_hide_the_gateways(env):
    rt, sent, prs = env
    prs.append(make_pr("https://d.example/view/c1", merged=True, merged_at=NOW, created_at=NOW))
    cycle(rt)
    rt.releases = [release("desktop-v0.1.0", 7), release("v1.1.0", 5)]
    releases(rt)
    assert [e["text"] for e in widgets.read("c1", "journal")["items"] if e["type"] == "release"] == ["v1.1.0"]


def test_a_pr_number_inside_a_title_is_not_a_shipped_pr(env):
    rt, sent, prs = env
    prs.append(make_pr("https://d.example/view/c1", merged=True, merged_at=NOW, created_at=NOW))
    cycle(rt)
    rt.releases = [{**release("v1.1.0", 6), "body": '- Revert "Journal (#5)" (#6)\n'}]
    releases(rt)
    assert [e["type"] for e in widgets.read("c1", "journal")["items"]] == ["pr"]


def test_a_release_without_the_pr_or_an_unreadable_listing_adds_nothing_and_is_retried(env):
    rt, sent, prs = env
    prs.append(make_pr("https://d.example/view/c1", merged=True, merged_at=NOW, created_at=NOW))
    cycle(rt)
    rt.releases = [release("v1.0.0", 4, 50)]  # (#50) must not match #5
    releases(rt)
    rt.releases = None
    releases(rt)
    assert [e["type"] for e in widgets.read("c1", "journal")["items"]] == ["pr"]
    rt.releases = [release("v1.1.0", 5)]
    releases(rt)
    assert [e["text"] for e in widgets.read("c1", "journal")["items"] if e["type"] == "release"] == ["v1.1.0"]


def test_a_release_the_journal_already_has_is_not_added_twice(env):
    rt, sent, prs = env
    prs.append(make_pr("https://d.example/view/c1", merged=True, merged_at=NOW, created_at=NOW))
    rt.releases = [release("v1.1.0", 5)]
    cycle(rt)
    releases(rt)
    pr_watcher._released.clear()  # the watcher forgets that it told the journal
    releases(rt)
    assert [e["type"] for e in widgets.read("c1", "journal")["items"]].count("release") == 1


def test_a_session_replaced_under_the_same_name_gets_no_release(env, monkeypatch):
    rt, sent, prs = env
    meta = Path(store.session_dir("c1")) / "meta.json"
    meta.write_text(json.dumps({"parent": "pm", "uid": "old"}))
    prs.append(make_pr("https://d.example/view/c1", merged=True, merged_at=NOW, created_at=NOW))
    cycle(rt)
    rt.releases = [release("v1.1.0", 5)]
    meta.write_text(json.dumps({"parent": "pm", "uid": "new"}))  # killed and its name reused
    cycle(rt)  # the old PR still matches the name; its recorded UID must stay
    releases(rt)
    assert [e["type"] for e in widgets.read("c1", "journal")["items"]] == ["pr"]


def test_repositories_read_longest_ago_go_first(env, monkeypatch):
    rt, sent, prs = env
    monkeypatch.setattr(pr_watcher, "_attempted", {"o/a": 5, "o/b": 1})
    order = []

    async def spy(repo, wanted):
        order.append(repo)
        return []

    monkeypatch.setattr(pr_watcher, "_releases", spy)
    monkeypatch.setattr(pr_watcher, "_unreleased", lambda rt_, now: [("o/a#1", "c1", ""), ("o/b#2", "c1", ""),
                                                                      ("o/c#3", "c1", "")])
    releases(rt)
    assert order == ["o/c", "o/b", "o/a"]


def test_a_release_beyond_the_first_page_is_found(env, monkeypatch):
    rt, sent, prs = env
    prs.append(make_pr("https://d.example/view/c1", merged=True, merged_at=NOW, created_at=NOW))
    cycle(rt)
    pages = {1: [{**release("v1.%d.0" % n, 100 + n), "draft": n == 0} for n in range(pr_watcher.RELEASES_PER_PAGE)],
             2: [release("v0.9.0", 5)]}
    inner = environments.run

    async def paged(argv, data=None, timeout=20):
        if argv[:2] == ["gh", "api"] and argv[2].startswith("repos/"):
            return json.dumps(pages.get(int(argv[2].rsplit("page=", 1)[1]), [])).encode()
        return await inner(argv, data, timeout)

    monkeypatch.setattr(environments, "run", paged)
    releases(rt)
    assert [e["text"] for e in widgets.read("c1", "journal")["items"] if e["type"] == "release"] == ["v0.9.0"]


def test_a_pr_tracked_before_the_journal_gets_its_entry_on_the_next_pass(env):
    rt, sent, prs = env
    prs.append(make_pr("https://d.example/view/c1", isDraft=True))  # opened before the watcher started
    cycle(rt)
    cycle(rt)
    assert pr_events("c1") == []  # no event replayed
    [entry] = widgets.read("c1", "journal")["items"]
    assert (entry["pr"], entry["state"], entry["v"]) == ("o/r#5", "draft", 1)


def test_old_prs_and_state_from_before_lifecycles_seed_silently(env):
    rt, sent, prs = env
    body = "https://d.example/view/c1"
    prs.append(make_pr(body, isDraft=True))  # opened before the watcher started
    cycle(rt)
    assert pr_events("pm") == []
    state = json.loads(pr_watcher._state_path().read_text())
    for value in state.values():
        del value["lifecycle"]  # state written by an older watcher
    pr_watcher._state_path().write_text(json.dumps(state))
    prs[:] = [make_pr(body)]
    cycle(rt)
    assert pr_events("pm") == []
    prs[:] = [make_pr(body, isDraft=True)]
    cycle(rt)
    assert pr_events("pm") == [("ready", "draft")]


def test_parentless_session_logs_only_its_own_events(env):
    rt, sent, prs = env
    prs.append(make_pr(body="https://d.example/view/c10", merged=True, merged_at=NOW))
    cycle(rt)
    assert pr_events("c10") == [(None, "merged")]
    assert pr_events("pm") == []


def test_merge_before_watcher_start_is_seeded_silently(env):
    rt, sent, prs = env
    prs.append(make_pr(body="https://d.example/view/c1", merged=True, merged_at=EARLIER))
    cycle(rt)
    cycle(rt)
    assert sent == []


def test_view_url_prefix_does_not_match_other_session(env):
    rt, sent, prs = env
    prs.append(make_pr(body="https://d.example/view/c10", merged=True, merged_at=NOW))
    cycle(rt)
    assert [n for n, _, _ in sent] == ["c10"]


def test_unowned_pr_sends_nothing(env):
    rt, sent, prs = env
    prs.append(make_pr(merged=True))
    cycle(rt)
    assert sent == []


def test_review_and_checks_after_seeding(env):
    rt, sent, prs = env
    body = "https://d.example/view/c1"
    prs.append(make_pr(body, reviews=[("r1", "COMMENTED")], checks=[("lint", "FAILURE")]))
    cycle(rt)
    assert sent == []  # first sight seeds silently
    prs[:] = [make_pr(body, reviews=[("r1", "COMMENTED"), ("r2", "CHANGES_REQUESTED")],
                      checks=[("lint", "FAILURE"), ("test", "FAILURE")])]
    cycle(rt)
    cycle(rt)
    assert [(n, k) for n, k, _ in sent] == [("c1", "review"), ("c1", "blocker")]
    assert "test" in sent[1][2] and "lint" not in sent[1][2]
    prs[:] = [make_pr(body, reviews=[("r1", "COMMENTED"), ("r2", "CHANGES_REQUESTED")],
                      checks=[("lint", "FAILURE")], sha="b2")]
    cycle(rt)
    assert sent[-1][1] == "blocker" and "lint" in sent[-1][2]


def test_gh_failure_is_quiet(env, monkeypatch):
    rt, sent, _ = env

    async def boom(argv, data=None, timeout=20):
        raise RuntimeError("not logged in")

    monkeypatch.setattr(environments, "run", boom)
    cycle(rt)
    assert sent == []


class Helper:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    async def call(self, data, timeout=15):
        self.calls.append(data)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def remote(rt, name, **state):
    rt.sessions[name] = {**session(name), "environment": "box", "target": {"type": "ssh"}, "cwd": "/w"}
    rt.remotes[name] = Helper(state)


def test_merge_notifies_remote_session_by_checkout(env):
    rt, sent, prs = env
    remote(rt, "r1", repo="git@github.com:o/r.git", branch="feat/x")
    prs.append(make_pr(merged=True, merged_at=NOW))
    cycle(rt)
    assert [(n, k) for n, k, _ in sent] == [("r1", "github")]
    assert "post-merge" in sent[0][2]


def test_merge_notifies_remote_session_by_view_url(env):
    rt, sent, prs = env
    remote(rt, "r1")
    prs.append(make_pr(body="see https://d.example/view/r1", merged=True, merged_at=NOW))
    cycle(rt)
    assert [(n, k) for n, k, _ in sent] == [("r1", "github")]


def test_remote_checkout_of_other_branch_or_repo_or_disconnected_is_skipped(env):
    rt, sent, prs = env
    remote(rt, "r1", repo="https://github.com/o/r", branch="other")
    remote(rt, "r2", repo="https://github.com/o/else", branch="feat/x")
    remote(rt, "r3", repo="https://github.com/o/r", branch="feat/x")
    rt.sessions["r3"]["connection"] = "disconnected"
    prs.append(make_pr(merged=True, merged_at=NOW))
    cycle(rt)
    assert sent == []


def test_local_checkout_still_matches(env, monkeypatch):
    rt, sent, prs = env

    async def fake_run(argv, data=None, timeout=20):
        if argv[0] == "gh":
            return json.dumps({"data": {"search": {"nodes": prs}}}).encode()
        return b"feat/x" if "rev-parse" in argv else b"https://github.com/o/r.git"

    monkeypatch.setattr(environments, "run", fake_run)
    prs.append(make_pr(merged=True, merged_at=NOW))
    cycle(rt)
    assert sent and sent[0][1] == "github"


def test_helper_checkout_reports_repo_and_branch(tmp_path, monkeypatch):
    import subprocess
    from devbox.remote import remote
    monkeypatch.setenv("DEVBOX_STATE_DIR", str(tmp_path / "state"))
    repo = tmp_path / "r"
    subprocess.run(["git", "init", "-q", "-b", "feat/x", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", "https://github.com/o/r.git"], check=True)
    assert remote.rpc({"operation": "checkout", "cwd": str(repo)}) == {"repo": "https://github.com/o/r.git", "branch": "feat/x"}
    assert "repo" not in remote.snapshot(["c1"], {})["states"]["c1"]


def test_helper_without_checkout_operation_is_no_match_not_disconnect(env):
    rt, sent, prs = env
    remote(rt, "r1")
    rt.remotes["r1"] = Helper(ValueError("Unknown remote operation"))
    prs.append(make_pr(merged=True, merged_at=NOW))
    cycle(rt)
    assert sent == []
    assert rt.sessions["r1"]["connection"] == "connected"
    assert rt.remotes["r1"].calls[0]["operation"] == "checkout"


def github_search(monkeypatch, prs):
    """Answer the watcher's search the way GitHub's legacy issue search does: each `-f NAME=QUERY` search returns
    the open PRs for `is:open` and the others for `closed:>=`, and nothing at all for a parenthesized OR group."""
    real = environments.run

    def found(query):
        if re.search(r"\(.* OR .*\)", query):
            return []
        return [p for p in prs if ("is:open" in query) == (p["state"] == "OPEN")]

    async def fake_run(argv, data=None, timeout=20):
        if argv[:3] != ["gh", "api", "graphql"] or "repository(" in argv[4]:
            return await real(argv, data, timeout)
        searches = dict(a.split("=", 1) for a in argv[4::2] if not a.startswith("query="))
        return json.dumps({"data": {name: {"nodes": found(q)} for name, q in searches.items()}}).encode()

    monkeypatch.setattr(environments, "run", fake_run)


def test_the_search_finds_open_prs_and_prs_merged_within_the_window(env, monkeypatch):
    rt, sent, prs = env
    github_search(monkeypatch, prs)
    remote(rt, "r1", repo="https://github.com/o/r", branch="feat/x")
    remote(rt, "r2", repo="https://github.com/o/r", branch="feat/y")
    prs.append(make_pr(isDraft=True, created_at=NOW))
    prs.append({**make_pr(merged=True, merged_at=NOW), "number": 6, "headRefName": "feat/y"})
    cycle(rt)
    assert {n: s["lifecycle"] for n, s in json.loads(pr_watcher._status_path().read_text()).items()} == {
        "r1": "draft", "r2": "merged"}
    assert [(n, k) for n, k, _ in sent] == [("r2", "github")]


def test_each_sessions_checkout_is_read_once_per_pass_whatever_the_number_of_prs(env):
    rt, sent, prs = env
    remote(rt, "r1", repo="https://github.com/o/r", branch="feat/x")
    remote(rt, "r2", repo="https://github.com/o/r", branch="other")
    prs.extend({**make_pr(created_at=NOW), "number": n, "headRefName": "feat/%d" % n} for n in range(6, 16))
    prs.append(make_pr(created_at=NOW))
    cycle(rt)
    assert [len(rt.remotes[n].calls) for n in ("r1", "r2")] == [1, 1]
    assert list(json.loads(pr_watcher._status_path().read_text())) == ["r1"]


def test_a_workers_pod_childs_pr_without_a_view_url_reaches_its_pm(env, monkeypatch, tmp_path):
    """A two-pod install: the child runs in the workers pod (a kubernetes target), its PR body has no view URL,
    and the helper's checkout names the PR's branch. The PM's log gets the PR's lifecycle and the finished report,
    and its digest rolls the report up into one finished line."""
    rt, sent, prs = env
    monkeypatch.setenv("DEVBOX_CONFIG", str(tmp_path / "config.toml"))
    github_search(monkeypatch, prs)
    remote(rt, "kid", repo="https://github.com/o/r.git", branch="feat/x")
    rt.sessions["kid"]["target"] = {"type": "kubernetes", "namespace": "devbox", "selector": "app=devbox-workers"}
    store.update_meta("kid", {"parent": "pm"})
    uid = store.ensure_uid("kid", create=True)
    prs[:] = [make_pr(isDraft=True, created_at=NOW)]
    cycle(rt)
    prs[:] = [checked(make_pr(reviewDecision="REVIEW_REQUIRED", mergeable="MERGEABLE", created_at=NOW), "SUCCESS")]
    cycle(rt)
    assert [(e["child"], e["from"], e["to"]) for e in events.read("pm", "pr")] == [
        ("kid", None, "draft"), ("kid", "draft", "ready")]
    [report] = events.read("pm", "child_finished")
    assert (report["child"], report["child_uid"], report["ref"]) == ("kid", uid, "o/r#5")
    body = messages.digest_due("pm", now=time.time() + messages.rollup_after() + 1, since=0)[0]
    assert body.startswith("finished: kid o/r#5 https://github.com/o/r/pull/5")


def test_a_session_with_two_prs_in_two_repos_shows_both(env, monkeypatch):
    rt, sent, prs = env
    prs.append(make_pr("https://d.example/view/c1", isDraft=True, created_at=NOW))
    other = {**make_pr("", created_at=NOW), "number": 7, "url": "https://github.com/acme/api/pull/7",
                                                            "repository": {"nameWithOwner": "acme/api"}, "updatedAt": NOW}
    store.update_meta("c1", {"prs": ["acme/api#7"]})
    fetched = []
    real = environments.run

    async def run(argv, data=None, timeout=20):
        if argv[0] == "gh" and any(a.startswith("number=") for a in argv):
            fetched.append(argv)
            return json.dumps({"data": {"repository": {"pullRequest": other}}}).encode()
        return await real(argv, data, timeout)

    monkeypatch.setattr(environments, "run", run)
    cycle(rt)
    got = json.loads((Path(store.state_dir()) / "pr-status.json").read_text())["c1"]
    assert [p["ref"] for p in got["prs"]] == ["acme/api#7", "o/r#5"]  # the newest first
    assert {p["ref"]: p["lifecycle"] for p in got["prs"]} == {"o/r#5": "draft", "acme/api#7": "ready"}
    assert got["ref"] == got["prs"][0]["ref"] and len(fetched) == 1
    assert sent == []  # a listed PR is shown, never messaged or merged


def test_a_listed_pr_the_search_already_returned_is_not_fetched_again(env, monkeypatch):
    rt, sent, prs = env
    prs.append(make_pr("https://d.example/view/c1", created_at=NOW))
    store.update_meta("c1", {"prs": ["o/r#5"]})

    async def fail(ref):
        raise AssertionError("fetched " + ref)

    monkeypatch.setattr(pr_watcher, "_fetch", fail)
    cycle(rt)
    got = json.loads((Path(store.state_dir()) / "pr-status.json").read_text())["c1"]
    assert [p["ref"] for p in got["prs"]] == ["o/r#5"]


def listed_pr(**extra):
    return {**make_pr("", created_at=NOW), "number": 7, "url": "https://github.com/acme/api/pull/7",
            "repository": {"nameWithOwner": "acme/api"}, "updatedAt": NOW, **extra}


def serve_listed(monkeypatch, answer):
    real = environments.run

    async def run(argv, data=None, timeout=20):
        if argv[0] == "gh" and any(a.startswith("number=") for a in argv):
            if isinstance(answer, Exception):
                raise answer
            return json.dumps({"data": {"repository": {"pullRequest": answer}}}).encode()
        return await real(argv, data, timeout)

    monkeypatch.setattr(environments, "run", run)


def listed_status():
    return json.loads((Path(store.state_dir()) / "pr-status.json").read_text()).get("c1")


def test_a_failed_fetch_keeps_the_listed_prs_last_summary_and_taking_it_off_the_list_drops_it(env, monkeypatch):
    rt, sent, prs = env
    store.update_meta("c1", {"prs": ["acme/api#7"]})
    serve_listed(monkeypatch, listed_pr())
    cycle(rt)
    assert [p["ref"] for p in listed_status()["prs"]] == ["acme/api#7"]
    serve_listed(monkeypatch, RuntimeError("rate limited"))
    cycle(rt)
    assert [p["ref"] for p in listed_status()["prs"]] == ["acme/api#7"]
    store.update_meta("c1", {"prs": []})
    cycle(rt)
    assert listed_status() is None


def test_listed_refs_match_the_search_without_regard_to_case(env, monkeypatch):
    rt, sent, prs = env
    prs.append({**make_pr("https://d.example/view/c1", created_at=NOW), "repository": {"nameWithOwner": "Acme/Web"}})
    store.update_meta("c1", {"prs": ["acme/web#5"]})

    async def fail(ref):
        raise AssertionError("fetched " + ref)

    monkeypatch.setattr(pr_watcher, "_fetch", fail)
    cycle(rt)
    assert [p["ref"] for p in listed_status()["prs"]] == ["Acme/Web#5"]


def test_a_merged_pr_that_left_the_search_stays_beside_an_open_one(env, monkeypatch):
    rt, sent, prs = env
    body = "https://d.example/view/c1"
    prs.append(make_pr(body, merged=True, merged_at=NOW, created_at=NOW))
    cycle(rt)
    prs[:] = [{**make_pr(body, created_at=NOW), "number": 6, "url": "https://github.com/o/r/pull/6"}]
    cycle(rt)
    assert sorted(p["ref"] for p in listed_status()["prs"]) == ["o/r#5", "o/r#6"]


def test_a_slow_listed_fetch_does_not_discard_the_finished_ones(env, monkeypatch):
    rt, sent, prs = env
    monkeypatch.setattr(pr_watcher, "LISTED_BUDGET", 0.2)
    store.update_meta("c1", {"prs": ["acme/api#7", "acme/slow#9"]})

    async def fetch(ref):
        if ref == "acme/slow#9":
            await asyncio.sleep(5)
        return listed_pr()

    monkeypatch.setattr(pr_watcher, "_fetch", fetch)
    cycle(rt)
    assert [p["ref"] for p in listed_status()["prs"]] == ["acme/api#7"]


def test_a_matched_merged_pr_that_is_also_listed_stays_after_it_leaves_the_list(env, monkeypatch):
    rt, sent, prs = env
    body = "https://d.example/view/c1"
    prs.append(make_pr(body, merged=True, merged_at=NOW, created_at=NOW))
    cycle(rt)
    prs[:] = []
    store.update_meta("c1", {"prs": ["o/r#5"]})
    serve_listed(monkeypatch, {**make_pr(body, merged=True, merged_at=NOW, created_at=NOW)})
    cycle(rt)
    store.update_meta("c1", {"prs": []})
    cycle(rt)
    assert [p["ref"] for p in listed_status()["prs"]] == ["o/r#5"]


FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "pr_status_graphql.json"


@pytest.fixture
def recorded(env, monkeypatch):
    rt, sent, _ = env
    for name in ("merged-one", "draft-one", "changes-one", "failing-one", "ready-one",
                 "review-one", "approved-one", "closed-one"):
        rt.sessions[name] = session(name)
    calls = []

    async def fake_run(argv, data=None, timeout=20):
        calls.append(argv)
        if argv[0] == "gh":
            return FIXTURE.read_bytes()
        raise RuntimeError("no git")

    monkeypatch.setattr(environments, "run", fake_run)
    return rt, calls


def status():
    return json.loads((Path(store.state_dir()) / "pr-status.json").read_text())


def test_status_file_from_recorded_response(recorded):
    rt, _ = recorded
    cycle(rt)
    got = status()
    assert {n: s["lifecycle"] for n, s in got.items()} == {
        "merged-one": "merged", "draft-one": "draft", "changes-one": "changes_requested",
        "failing-one": "checks_failed", "ready-one": "merge_ready", "review-one": "ready",
        "approved-one": "approved", "closed-one": "closed"}
    assert set(pr_watcher.LIFECYCLES) == {s["lifecycle"] for s in got.values()}  # every state is recorded
    failing = got["failing-one"]
    assert failing["failed"] == ["test"] and failing["checks"] == "FAILURE"
    assert failing["ref"] == "acme/billing#44" and failing["issue"]["ref"] == "acme/billing#12"
    assert failing["issue"]["title"] == "Fix totals" and failing["issue"]["state"] == "OPEN"
    assert failing["state"] == "OPEN" and failing["updated_at"] > 0


def test_status_costs_no_extra_gh_calls_and_is_not_rewritten(recorded):
    rt, calls = recorded
    cycle(rt)
    assert len([c for c in calls if c[:3] == ["gh", "api", "graphql"]]) == 1  # the release reads are separate
    path = Path(store.state_dir()) / "pr-status.json"
    mtime = path.stat().st_mtime_ns
    cycle(rt)
    assert path.stat().st_mtime_ns == mtime


def test_status_lifecycle_rules():
    life = pr_watcher.lifecycle
    assert life("OPEN", False, "REVIEW_REQUIRED", "SUCCESS", "MERGEABLE") == "ready"
    assert life("OPEN", False, "APPROVED", "PENDING", "MERGEABLE") == "approved"
    assert life("OPEN", False, "APPROVED", "SUCCESS", "MERGEABLE") == "merge_ready"
    assert life("OPEN", False, None, None, "MERGEABLE") == "merge_ready"
    assert life("OPEN", False, None, "SUCCESS", "CONFLICTING") == "ready"
    assert life("OPEN", True, "APPROVED", "FAILURE", "MERGEABLE") == "draft"
    assert life("CLOSED", False, None, None, None) == "closed"


def test_merged_status_outlives_query_window_but_vanished_open_pr_is_dropped(recorded, monkeypatch):
    rt, _ = recorded
    cycle(rt)

    async def empty(argv, data=None, timeout=20):
        return json.dumps({"data": {"search": {"nodes": []}}}).encode()

    monkeypatch.setattr(environments, "run", empty)
    del rt.sessions["ready-one"]
    cycle(rt)
    assert list(status()) == ["merged-one"]


def test_gh_failure_keeps_status_file(recorded, monkeypatch):
    rt, _ = recorded
    cycle(rt)
    before = status()

    async def boom(argv, data=None, timeout=20):
        raise RuntimeError("down")

    monkeypatch.setattr(environments, "run", boom)
    cycle(rt)
    assert status() == before


def test_an_answer_with_graphql_errors_keeps_status_file(recorded, monkeypatch):
    rt, _ = recorded
    cycle(rt)
    before = status()

    async def errors(argv, data=None, timeout=20):
        return json.dumps({"data": None, "errors": [{"message": "Something went wrong"}]}).encode()

    monkeypatch.setattr(environments, "run", errors)
    asyncio.run(pr_watcher._cycle(rt))  # not swallowed by cycle's caller: the pass must skip, not raise
    assert status() == before


def test_hub_reads_the_file_the_watcher_wrote(recorded):
    from devbox.runtime import status_hub
    rt, _ = recorded
    cycle(rt)
    hub = status_hub.StatusHub.__new__(status_hub.StatusHub)
    hub._pr = (None, {})
    assert hub._read_prs()["failing-one"]["lifecycle"] == "checks_failed"


# --- merge policy ---------------------------------------------------------------

REFUSED = (Path(__file__).resolve().parents[2] / "fixtures" / "gh_merge_refused.txt").read_text()


def ready_pr(sha="a1", **extra):
    pr = make_pr("https://d.example/view/c1", sha=sha, reviewDecision="APPROVED", mergeable="MERGEABLE", **extra)
    pr["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["state"] = "SUCCESS"
    pr["repository"]["viewerDefaultMergeMethod"] = "SQUASH"
    return pr


@pytest.fixture
def merges(env, monkeypatch):
    """gh calls: the search answers with PRS; `gh pr merge` is recorded and refused while REFUSE is set."""
    rt, sent, prs = env
    calls, refuse = [], []

    async def fake_run(argv, data=None, timeout=20):
        if argv[:3] == ["gh", "pr", "merge"]:
            calls.append(argv[3:])
            if refuse:
                raise RuntimeError(REFUSED)
            return b""
        if argv[0] == "gh":
            return json.dumps({"data": {"search": {"nodes": prs}}}).encode()
        raise RuntimeError("no git")

    monkeypatch.setattr(environments, "run", fake_run)
    return rt, prs, calls, refuse


def merge_events(name):
    return [(e["result"], e["summary"]) for e in events.read(name, "pr_merge")]


def test_policy_off_by_default_never_merges(merges):
    rt, prs, calls, _ = merges
    assert store.read_meta("pm")["merge_policy"] == "off"
    prs.append(ready_pr())
    cycle(rt)
    cycle(rt)
    assert calls == [] and merge_events("pm") == []


def test_merge_when_ready_merges_once_with_the_default_method(merges):
    rt, prs, calls, _ = merges
    store.update_meta("pm", {"merge_policy": "merge-when-ready"})
    prs.append(make_pr("https://d.example/view/c1", reviewDecision="APPROVED", mergeable="MERGEABLE"))
    cycle(rt)
    assert calls == []  # approved, checks not green: not merge_ready yet
    prs[:] = [ready_pr()]
    cycle(rt)
    cycle(rt)
    assert calls == [["https://github.com/o/r/pull/5", "--squash", "--subject", "T (#5)",
                      "--body", "https://d.example/view/c1"]]
    assert merge_events("pm") == [("merged", "merged by the merge policy")]
    assert merge_events("c1") == merge_events("pm")


def test_a_refused_merge_is_surfaced_once_and_not_retried_until_the_branch_moves(merges):
    rt, prs, calls, refuse = merges
    store.update_meta("pm", {"merge_policy": "merge-when-ready"})
    refuse.append(True)
    prs.append(ready_pr())
    for _ in range(3):
        cycle(rt)
    assert len(calls) == 1  # never retried in a loop
    assert merge_events("pm") == [("refused", "merge refused: X Pull request acme/billing#45 is not mergeable: "
                                              "the base branch policy prohibits the merge.")]
    prs[:] = [ready_pr(sha="b2")]  # a new push: one more try
    cycle(rt)
    cycle(rt)
    assert len(calls) == 2 and len(merge_events("pm")) == 2


def test_auto_merge_is_enabled_once_and_not_on_drafts(merges):
    rt, prs, calls, _ = merges
    store.update_meta("pm", {"merge_policy": "auto-merge"})
    prs.append(make_pr("https://d.example/view/c1", isDraft=True))
    cycle(rt)
    assert calls == []
    prs[:] = [make_pr("https://d.example/view/c1", reviewDecision="REVIEW_REQUIRED")]
    cycle(rt)
    prs[:] = [make_pr("https://d.example/view/c1", reviewDecision="REVIEW_REQUIRED",
                      autoMergeRequest={"enabledAt": "2026-12-01T00:00:00Z"})]
    cycle(rt)
    assert calls == [["https://github.com/o/r/pull/5", "--squash", "--subject", "T (#5)",
                      "--body", "https://d.example/view/c1", "--auto"]]  # no default method: squash
    assert merge_events("pm") == [("enabled", "auto-merge enabled")]


def test_policy_is_the_direct_parents(merges):
    rt, prs, calls, _ = merges
    store.update_meta("c10", {"merge_policy": "merge-when-ready"})  # not c1's parent
    prs.append(ready_pr())
    cycle(rt)
    assert calls == []
    assert pr_watcher.merge_policy(rt, "c10") == "off"  # no parent at all


def test_merge_message_is_explicit_and_drops_attribution_trailers():
    body = ("Fixes the retry.\r\n\r\nCo-Authored-By: Claude <noreply@anthropic.com>\r\n"
            "Claude-Session: https://claude.ai/code/session_01X\n\n"
            "🤖 Generated with [Claude Code](https://claude.com/claude-code)\n\n"
            "https://claude.ai/code/session_01X\n")
    pr = make_pr(body, title="Retry invoices")
    pr["number"], pr["title"] = 41, "Retry invoices"
    for method, flag in (("SQUASH", "--squash"), ("MERGE", "--merge"), (None, "--squash")):
        pr["repository"]["viewerDefaultMergeMethod"] = method
        assert pr_watcher.merge_args(pr) == [flag, "--subject", "Retry invoices (#41)", "--body", "Fixes the retry."]
    pr["repository"]["viewerDefaultMergeMethod"] = "REBASE"
    assert pr_watcher.merge_args(pr) == ["--rebase"]  # a rebase keeps the commits and has no message


def test_listed_fetches_start_with_the_least_recently_fetched(env, monkeypatch):
    rt, sent, prs = env
    monkeypatch.setattr(pr_watcher, "FETCH_CONCURRENCY", 1)
    monkeypatch.setattr(pr_watcher, "_fetched", {"acme/b#2": 5.0})
    store.update_meta("c1", {"prs": ["acme/b#2", "acme/a#1"]})
    order = []

    async def fetch(ref):
        order.append(ref)

    monkeypatch.setattr(pr_watcher, "_fetch", fetch)
    cycle(rt)
    assert order == ["acme/a#1", "acme/b#2"]


# --- CI waits -----------------------------------------------------------------

JOB = "https://github.com/o/r/actions/runs/7/job/%d"


def run_node(name, status="COMPLETED", conclusion="SUCCESS", job=None, done_at=None):
    node = {"__typename": "CheckRun", "name": name, "status": status, "conclusion": conclusion,
            "detailsUrl": JOB % job if job else ""}
    return {**node, "completedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(done_at))} if done_at else node


def ci_pr(nodes, sha="a1b2c3d4", **extra):
    pr = make_pr("", sha=sha, created_at=NOW, **extra)
    pr["commits"]["nodes"][0]["commit"]["statusCheckRollup"] = {"state": "X", "contexts": {"nodes": nodes}} if nodes else None
    return pr


@pytest.fixture
def waits(env, monkeypatch):
    """ENV whose gh answers the one-PR query with `node[0]`, the commit query with `node[1]` and a job's log
    with `logs[job id]`."""
    rt, sent, prs = env
    node, logs, calls = [None, None], {}, []

    rt.runs = []  # what `gh run list` answers, newest first; `gh run view N` answers run N of it

    async def fake_run(argv, data=None, timeout=20):
        calls.append(argv)
        if argv[:3] == ["gh", "run", "list"]:
            if rt.runs is None:
                raise RuntimeError("could not find any workflows named nope")
            return json.dumps(rt.runs).encode()
        if argv[:3] == ["gh", "run", "view"]:
            return json.dumps(next(r for r in rt.runs if str(r["databaseId"]) == argv[3])).encode()
        if argv[:2] == ["gh", "api"] and argv[2].endswith("/logs"):
            return logs[argv[2].split("/")[-2]].encode()
        if argv[0] == "gh" and any(a.startswith("rev=") for a in argv):
            return json.dumps({"data": {"repository": {"object": node[1]}}}).encode()
        if argv[0] == "gh" and any(a.startswith("number=") for a in argv):
            return json.dumps({"data": {"repository": {"pullRequest": node[0]}}}).encode()
        if argv[0] == "gh":
            return json.dumps({"data": {"search": {"nodes": prs}}}).encode()
        raise RuntimeError("no git")

    monkeypatch.setattr(environments, "run", fake_run)
    monkeypatch.setattr(environments, "run_tail", lambda argv, limit, timeout=20: environments.run(argv, timeout=timeout))
    monkeypatch.setattr(pr_watcher, "_needs_poll", {})
    add = pr_watcher.ci_waits.add

    def add_with_uid(session, ref, timeout=None, pane=None, uid=None, now=None, **watch):
        """A wait of a live session carries its uid, as Runtime.wait_ci stores it."""
        return add(session, ref, timeout, pane, store.ensure_uid(session, create=True) if uid is None else uid, now,
                   **watch)

    monkeypatch.setattr(pr_watcher.ci_waits, "add", add_with_uid)
    return rt, sent, prs, node, logs, calls


def wait_cycle(rt, now=None):
    asyncio.run(pr_watcher.wait_cycle(rt, now))


def test_a_wait_ends_with_one_message_when_ci_passes(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5", pane="2")
    assert pr_watcher.ci_waits.pending()
    node[0] = ci_pr([run_node("lint"), run_node("test", status="IN_PROGRESS", conclusion=None)])
    wait_cycle(rt)
    assert sent == [] and pr_watcher.ci_waits.waiting("c1", "O/R#5")
    node[0] = ci_pr([run_node("lint"), run_node("test")])
    wait_cycle(rt)
    wait_cycle(rt)
    assert sent == [("c1", "github", "CI passed on o/r#5 at a1b2c3d: 2 checks (https://github.com/o/r/pull/5)")]
    assert not pr_watcher.ci_waits.pending()


def test_a_wait_message_names_what_it_waited_on(waits, monkeypatch):
    rt, sent, prs, node, logs, calls = waits
    told = []

    async def route(rt_, sender, name, pane, kind, body, urgency=None, refs=None, **_):
        told.append(refs)
    monkeypatch.setattr(pr_watcher.message_router, "_route", route)
    pr_watcher.ci_waits.add("c1", "o/r#5", pane="2")
    node[0] = ci_pr([run_node("test")])
    wait_cycle(rt)
    wait_cycle(rt)
    assert told == [{"pr": "o/r#5"}]


@pytest.mark.parametrize("wait, refs", [
    ({"ref": "o/r#5"}, {"pr": "o/r#5"}),
    ({"ref": "o/r@" + "a" * 40}, {}),
    ({"ref": "o/r", "watch": "run", "workflow": "ci.yml"}, {}),
    ({"ref": "o/r", "watch": "run", "workflow": "ci.yml", "run_id": 991}, {"run": 991}),
    ({"ref": "kid", "watch": "child"}, {"children": ["kid"]}),
])
def test_message_refs_name_the_pr_run_or_child(wait, refs):
    assert pr_watcher.ci_waits.message_refs(wait) == refs


def test_a_failed_check_ends_the_wait_with_its_log_tail_and_no_blocker_follows(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5")
    logs["9"] = ("2026-12-21T10:00:00.1234567Z ##[group]Run pytest\n"
                 "2026-12-21T10:00:01.0000000Z \x1b[31mE   assert 1 == 2\x1b[0m\n"
                 "2026-12-21T10:00:02.0000000Z ##[error]Process completed with exit code 1.\n"
                 "2026-12-21T10:00:03.0000000Z Post job cleanup.\n")
    failing = [run_node("lint"), run_node("test", conclusion="FAILURE", job=9),
               run_node("e2e", status="IN_PROGRESS", conclusion=None)]
    prs.append({**ci_pr([run_node("test", status="IN_PROGRESS", conclusion=None)]), "body": "https://d.example/view/c1"})
    cycle(rt)
    prs[:] = [{**ci_pr(failing), "body": "https://d.example/view/c1"}]
    cycle(rt)  # the watcher's own pass sees the failure first: the pending wait reports it, not a blocker
    node[0] = ci_pr(failing)
    wait_cycle(rt)
    cycle(rt)
    [(name, kind, body)] = sent
    assert (name, kind) == ("c1", "github")
    assert body.startswith("CI failed on o/r#5 at a1b2c3d: test (1 still running) (https://github.com/o/r/pull/5)")
    assert "test: " + JOB % 9 in body
    assert "  E   assert 1 == 2\n  ##[error]Process completed with exit code 1." in body and "cleanup" not in body


def test_failed_checks_still_send_a_blocker_without_a_wait(waits):
    rt, sent, prs, node, logs, calls = waits
    prs.append({**ci_pr([run_node("lint")]), "body": "https://d.example/view/c1"})
    cycle(rt)
    prs[:] = [{**ci_pr([run_node("lint", conclusion="FAILURE")]), "body": "https://d.example/view/c1"}]
    cycle(rt)
    assert [(n, k) for n, k, _ in sent] == [("c1", "blocker")]


def test_a_push_while_waiting_waits_for_the_new_head(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5")
    node[0] = ci_pr([run_node("test", status="QUEUED", conclusion=None)], sha="aaaaaaa1")
    wait_cycle(rt)
    node[0] = ci_pr([run_node("test", status="QUEUED", conclusion=None)], sha="bbbbbbb2")
    wait_cycle(rt)
    assert pr_watcher.ci_waits.listing("c1")[0]["sha"] == "bbbbbbb2"
    node[0] = ci_pr([run_node("test")], sha="bbbbbbb2")
    wait_cycle(rt)
    assert "at bbbbbbb:" in sent[0][2]


def test_a_wait_that_runs_out_of_time_says_what_is_still_running(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5", timeout=600, now=1000)
    node[0] = ci_pr([run_node("build", status="IN_PROGRESS", conclusion=None)])
    wait_cycle(rt, now=1500)
    assert sent == []
    wait_cycle(rt, now=1600)
    assert sent == [("c1", "github", "Stopped waiting for CI on o/r#5 after 0.2h with build still running "
                                     "(https://github.com/o/r/pull/5)")]
    assert not pr_watcher.ci_waits.pending()


def test_a_commit_with_no_checks_ends_the_wait_after_the_grace(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5", now=1000)
    node[0] = ci_pr([])
    wait_cycle(rt, now=1000)
    wait_cycle(rt, now=1000 + pr_watcher.ci_waits.NO_CHECKS_GRACE - 1)
    assert sent == []
    wait_cycle(rt, now=1000 + pr_watcher.ci_waits.NO_CHECKS_GRACE)
    assert sent[0][2].startswith("No checks reported on o/r#5 at a1b2c3d")


def test_a_pass_waits_for_checks_that_have_not_been_created_yet(waits):
    rt, sent, prs, node, logs, calls = waits
    settle = pr_watcher.ci_waits.SETTLE
    pr_watcher.ci_waits.add("c1", "o/r#5", now=1000)
    node[0] = ci_pr([run_node("lint", done_at=1000)])  # `test` is not created yet
    wait_cycle(rt, now=1005)
    assert sent == [] and pr_watcher.ci_waits.waiting("c1", "o/r#5")
    node[0] = ci_pr([run_node("lint", done_at=1000), run_node("test", status="QUEUED", conclusion=None)])
    wait_cycle(rt, now=1000 + settle + 5)  # the lint pass is old enough, but a check is running
    assert sent == []
    node[0] = ci_pr([run_node("lint", done_at=1000), run_node("test", done_at=1200)])
    wait_cycle(rt, now=1200 + settle - 1)
    assert sent == []
    wait_cycle(rt, now=1200 + settle)
    assert sent == [("c1", "github", "CI passed on o/r#5 at a1b2c3d: 2 checks (https://github.com/o/r/pull/5)")]


def test_a_pass_that_was_read_long_after_it_finished_ends_the_wait_at_once(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5", now=5000)
    node[0] = ci_pr([run_node("lint", done_at=1000)])
    wait_cycle(rt, now=5000)
    assert [m[2][:9] for m in sent] == ["CI passed"]


def test_a_cancel_waits_out_the_settle_window_but_a_failure_does_not(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5", now=1000)
    node[0] = ci_pr([run_node("lint", conclusion="CANCELLED", done_at=1000)])
    wait_cycle(rt, now=1001)
    assert sent == []
    wait_cycle(rt, now=1000 + pr_watcher.ci_waits.SETTLE)
    assert [m[2][:12] for m in sent] == ["CI cancelled"]
    pr_watcher.ci_waits.add("c1", "o/r#5", now=2000, pane="2")
    node[0] = ci_pr([run_node("lint", conclusion="FAILURE", done_at=2000)])
    wait_cycle(rt, now=2001)
    assert [m[2][:9] for m in sent[1:]] == ["CI failed"]


def test_a_settling_pr_is_read_by_poll_since_no_event_ends_the_window(waits):
    settle = pr_watcher.ci_waits.SETTLE
    pr = ci_pr([run_node("lint", done_at=1000)])
    assert pr_watcher._push_blind(pr, 1000 + settle - 1)
    assert not pr_watcher._push_blind(pr, 1000 + settle)


def test_a_merge_or_close_ends_the_wait_with_a_message(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5")
    node[0] = {**ci_pr([]), "merged": True, "state": "MERGED"}
    wait_cycle(rt)  # the owner hears too: its merged message may have gone out before the wait began
    assert sent == [("c1", "github", "o/r#5 was merged; stopped waiting for its CI (https://github.com/o/r/pull/5)")]
    pr_watcher.ci_waits.add("c1", "o/r#5")
    node[0] = {**ci_pr([]), "state": "CLOSED"}
    wait_cycle(rt)
    assert "was closed" in sent[-1][2] and not pr_watcher.ci_waits.pending()


def test_the_waits_of_ended_sessions_go(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("gone", "o/r#5")
    node[0] = ci_pr([run_node("t")])
    wait_cycle(rt)
    assert sent == [] and not pr_watcher.ci_waits.pending()


def test_wait_ci_defaults_to_the_sessions_pr_and_takes_a_bare_number(env):
    rt, sent, prs = env
    with pytest.raises(ValueError, match="no known PR"):
        rt.wait_ci("c10", {})
    store.update_meta("c10", {"prs": ["o/r#4"]})
    assert rt.wait_ci("c10", {"pane": "1"})["wait"]["ref"] == "o/r#4"
    assert rt.wait_ci("c10", {"pr": "7", "timeout": 90})["wait"]["ref"] == "o/r#7"
    assert rt.wait_ci("c10", {"pr": "https://github.com/o/r/pull/8"})["wait"]["ref"] == "o/r#8"
    assert [w["ref"] for w in rt.wait_ci("c10", {"action": "list"})["waits"]] == ["o/r#4", "o/r#7", "o/r#8"]
    assert rt.wait_ci("c10", {"action": "cancel", "pr": "#7"}) == {"cancelled": ["o/r#7"]}
    assert rt.wait_ci("c10", {"action": "cancel"}) == {"cancelled": ["o/r#4", "o/r#8"]}


def test_wait_ci_takes_a_commit_and_cancels_it_by_any_case_of_its_repository(env):
    rt, sent, prs = env
    assert rt.wait_ci("c10", {"pr": "O/R@release/1.2"})["wait"]["ref"] == "O/R@release/1.2"
    assert rt.wait_ci("c10", {"action": "cancel", "pr": "o/r@release/1.2"}) == {"cancelled": ["O/R@release/1.2"]}


def commit_node(nodes, sha="c0ffee1234"):
    return {"oid": sha, "statusCheckRollup": {"state": "X", "contexts": {"nodes": nodes}} if nodes else None}


def test_a_commit_wait_pins_the_branch_head_and_reports_its_ci(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r@main")
    node[1] = commit_node([run_node("image", status="IN_PROGRESS", conclusion=None)])
    wait_cycle(rt)
    assert pr_watcher.ci_waits.listing("c1")[0]["sha"] == "c0ffee1234"
    node[1] = commit_node([run_node("image")])
    wait_cycle(rt)
    revs = [a for argv in calls for a in argv if a.startswith("rev=")]
    assert revs == ["rev=main^{commit}", "rev=c0ffee1234^{commit}"]  # pinned: a later push to main does not move the wait
    assert sent == [("c1", "github", "CI passed on o/r@main at c0ffee1: 1 checks "
                                     "(https://github.com/o/r/commit/c0ffee1234)")]


def test_a_commit_wait_reports_a_failed_job_of_a_tag(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r@v1.2.0")
    logs["4"] = "##[error]push denied\n"
    node[1] = commit_node([run_node("release", conclusion="FAILURE", job=4)])  # GitHub peels the tag (^{commit})
    wait_cycle(rt)
    assert sent[0][2].startswith("CI failed on o/r@v1.2.0 at c0ffee1: release (https://github.com/o/r/commit/c0ffee1234)")
    assert sent[0][2].endswith("release: %s\n  ##[error]push denied" % (JOB % 4))


def test_an_unread_branch_with_a_hash_links_to_the_whole_branch(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r@feature/fix#123", timeout=60, now=1000)
    wait_cycle(rt, now=1060)
    assert sent[0][2].endswith("(https://github.com/o/r/commit/feature%2Ffix%23123)")


def test_an_unknown_commit_times_out(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r@nope", timeout=60, now=1000)
    wait_cycle(rt, now=1030)
    assert sent == []
    wait_cycle(rt, now=1060)
    assert sent[0][2].startswith("Stopped waiting for CI on o/r@nope after ")


LOGGED_OUT = ("To get started with GitHub CLI, please run:  gh auth login\n"
              "Alternatively, populate the GH_TOKEN environment variable with a GitHub API authentication token.")


def gh_fails(monkeypatch, error):
    """Make every `gh api graphql` call raise ERROR, or with a list the next ones, each popped from its front: once
    the list is empty gh works again."""
    real = environments.run

    async def failing(argv, data=None, timeout=20):
        if argv[:3] == ["gh", "api", "graphql"] and (not isinstance(error, list) or error):
            raise error.pop(0) if isinstance(error, list) else error
        return await real(argv, data, timeout)

    monkeypatch.setattr(environments, "run", failing)


def test_a_wait_ends_at_once_when_the_gateways_gh_is_not_logged_in(waits, monkeypatch):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5", now=1000)
    gh_fails(monkeypatch, RuntimeError(LOGGED_OUT))
    wait_cycle(rt, now=1015)
    assert sent == [("c1", "github", "Stopped waiting for CI on o/r#5: the gateway's gh is not logged in "
                                     "(Settings → Integrations → GitHub, gh auth login or GH_TOKEN) (https://github.com/o/r/pull/5)")]
    assert not pr_watcher.ci_waits.pending()


def test_a_commit_wait_ends_at_once_when_github_refuses_the_token(waits, monkeypatch):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r@main", now=1000)
    gh_fails(monkeypatch, RuntimeError("HTTP 401: Bad credentials (https://api.github.com/graphql)"))
    wait_cycle(rt, now=1015)
    [(_, _, body)] = sent
    assert body.startswith("Stopped waiting for CI on o/r@main: GitHub refused the gateway's gh token (HTTP 401")
    assert body.endswith("(https://github.com/o/r/commit/main)")


def test_a_wait_whose_reads_all_fail_says_so_when_it_times_out(waits, monkeypatch):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5", timeout=600, now=1000)
    gh_fails(monkeypatch, RuntimeError("HTTP 502: Bad Gateway"))
    wait_cycle(rt, now=1015)
    assert sent == [] and pr_watcher.ci_waits.listing("c1")[0]["unread"] == "HTTP 502: Bad Gateway"
    wait_cycle(rt, now=1600)  # past the deadline: no fetch, the stored reason is used
    assert sent == [("c1", "github", "Stopped waiting for CI on o/r#5 after 0.2h: could not read it from GitHub "
                                     "(HTTP 502: Bad Gateway) (https://github.com/o/r/pull/5)")]


def test_a_wait_read_once_keeps_its_running_checks_when_later_reads_fail(waits, monkeypatch):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5", timeout=600, now=1000)
    node[0] = ci_pr([run_node("build", status="IN_PROGRESS", conclusion=None)])
    wait_cycle(rt, now=1015)
    gh_fails(monkeypatch, RuntimeError("HTTP 502: Bad Gateway"))
    wait_cycle(rt, now=1030)
    wait_cycle(rt, now=1600)
    assert sent == [("c1", "github", "Stopped waiting for CI on o/r#5 after 0.2h with build still running "
                                     "(https://github.com/o/r/pull/5)")]


def test_wait_ci_refuses_a_wait_while_the_gateways_gh_is_logged_out(waits, monkeypatch):
    rt, sent, prs, node, logs, calls = waits
    store.update_meta("c10", {"prs": ["o/r#4"]})
    rt.wait_ci("c10", {"pr": "o/r#3"})
    gh_fails(monkeypatch, [RuntimeError(LOGGED_OUT)])
    cycle(rt)
    with pytest.raises(ValueError, match="devbox cannot check CI: the gateway's gh is not logged in"):
        rt.wait_ci("c10", {})
    assert [w["ref"] for w in rt.wait_ci("c10", {"action": "list"})["waits"]] == ["o/r#3"]
    assert rt.wait_ci("c10", {"action": "cancel"}) == {"cancelled": ["o/r#3"]}
    cycle(rt)  # gh works again
    assert rt.wait_ci("c10", {})["wait"]["ref"] == "o/r#4"


def test_the_watcher_logs_when_gh_starts_failing_and_when_it_works_again(waits, monkeypatch, capsys):
    rt, sent, prs, node, logs, calls = waits
    gh_fails(monkeypatch, [RuntimeError(LOGGED_OUT), RuntimeError(LOGGED_OUT)])
    cycle(rt)
    cycle(rt)
    cycle(rt)
    assert [line for line in capsys.readouterr().err.splitlines() if line.startswith("github:")] == [
        "github: api reads failing (auth): not logged in", "github: api reads work again"]


def pr_reads(calls):
    return sum(1 for argv in calls if any(a.startswith("number=") for a in argv))


def test_a_pushed_pr_is_read_only_when_push_says_it_has_news(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5")
    node[0] = ci_pr([run_node("test", status="IN_PROGRESS", conclusion=None)])
    rt.pr_events._attached.add("o/r#5")  # its listener is attached
    wait_cycle(rt)
    assert pr_reads(calls) == 0 and rt.pr_events.counts["skipped_polls"] == 1
    asyncio.run(pr_watcher.wait_cycle(rt, due={"o/r#5"}, polling=False))
    assert pr_reads(calls) == 1 and rt.pr_events.counts["pushed_reads"] == 1
    node[0] = ci_pr([run_node("test")])
    asyncio.run(pr_watcher.wait_cycle(rt, due={"o/r#5"}, polling=False))
    assert sent == [("c1", "github", "CI passed on o/r#5 at a1b2c3d: 1 checks (https://github.com/o/r/pull/5)")]


def test_a_push_pass_reads_nothing_else(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5")
    pr_watcher.ci_waits.add("c1", "o/r@main")
    node[0], node[1] = ci_pr([run_node("t", status="QUEUED", conclusion=None)]), None
    asyncio.run(pr_watcher.wait_cycle(rt, due=set(), polling=False))
    assert calls == []


def test_a_pr_whose_listener_is_down_or_absent_is_polled(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5")
    node[0] = ci_pr([run_node("test", status="IN_PROGRESS", conclusion=None)])
    wait_cycle(rt)
    rt.pr_events._attached.add("o/r#5")
    wait_cycle(rt)
    rt.pr_events._attached.discard("o/r#5")  # the stream dropped: polling resumes
    wait_cycle(rt)
    assert pr_reads(calls) == 2


def test_a_pushed_pr_with_a_pending_commit_status_or_no_checks_keeps_polling(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5")
    rt.pr_events._attached.add("o/r#5")
    status = {"__typename": "StatusContext", "context": "ci/jenkins", "state": "PENDING", "targetUrl": ""}
    node[0] = ci_pr([status])
    asyncio.run(pr_watcher.wait_cycle(rt, due={"o/r#5"}, polling=False))
    wait_cycle(rt)  # statuses send no events
    assert pr_reads(calls) == 2
    node[0] = ci_pr([])
    wait_cycle(rt)
    wait_cycle(rt)  # no checks yet: only a read can find "no checks reported"
    assert pr_reads(calls) == 4
    node[0] = ci_pr([run_node("test", status="IN_PROGRESS", conclusion=None)])
    wait_cycle(rt)
    wait_cycle(rt)
    assert pr_reads(calls) == 5


def test_push_listens_on_waited_prs_only_and_not_while_gh_is_logged_out(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "O/R#5")
    pr_watcher.ci_waits.add("c1", "o/r@main")
    assert pr_watcher.push_refs() == {"o/r#5": "O/R#5"}
    pr_watcher.github_health.note("api", RuntimeError(LOGGED_OUT))
    assert pr_watcher.push_refs() == {}


def test_a_ci_wait_pass_cut_off_leaves_what_push_said_due(waits, monkeypatch):
    rt, sent, prs, node, logs, calls = waits
    passes = []

    async def cut_off(rt_, now=None, due=frozenset(), polling=True):
        passes.append((set(due), polling))
        raise asyncio.TimeoutError

    monkeypatch.setattr(pr_watcher, "wait_cycle", cut_off)
    rt.pr_events.requeue({"o/r#5"})
    asyncio.run(rt._ci_wait_cycle(polling=False))
    assert passes == [({"o/r#5"}, False)] and rt.pr_events.take_due() == {"o/r#5"}


def test_parse_ref_forms():
    parse = pr_watcher.ci_waits.parse_ref
    assert parse("O/R@Feature/X") == "O/R@Feature/X" and parse("o/r@0123abc", known="o/r#1") == "o/r@0123abc"
    assert parse("o/r@v1.2.3+build.1") == "o/r@v1.2.3+build.1" and parse("o/r@feature/fix#123") == "o/r@feature/fix#123"
    assert parse("o/r.js#12") == parse("https://github.com/o/r.js/pull/12/checks") == "o/r.js#12"
    assert parse("#3", known="o/r#1") == "o/r#3"
    with pytest.raises(ValueError):
        parse("12")
    with pytest.raises(ValueError):
        parse("not a pr")


def test_action_required_and_stale_conclusions_fail_the_wait(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5")
    node[0] = ci_pr([run_node("lint"), run_node("deploy", conclusion="ACTION_REQUIRED")])
    wait_cycle(rt)
    assert sent[0][2].startswith("CI failed on o/r#5 at a1b2c3d: deploy (")


def test_the_rollup_state_covers_checks_past_the_first_50(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5")
    node[0] = ci_pr([run_node("lint")])
    node[0]["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["state"] = "PENDING"
    wait_cycle(rt)
    assert sent == []
    node[0]["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["state"] = "FAILURE"
    wait_cycle(rt)
    assert sent[0][2] == "CI failed on o/r#5 at a1b2c3d: a check past the first 50 (https://github.com/o/r/pull/5)"


def set_rollup(pr, state):
    pr["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["state"] = state


def test_a_cancelled_check_with_the_rest_passing_ends_the_wait_as_cancelled_not_failed(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5")
    node[0] = ci_pr([run_node("lint"), run_node("macos", conclusion="CANCELLED", job=7)])
    set_rollup(node[0], "FAILURE")  # GitHub rolls a cancelled check up as a failure
    wait_cycle(rt)
    assert sent == [("c1", "github", "CI cancelled on o/r#5 at a1b2c3d: macos (https://github.com/o/r/pull/5)")]
    assert not any("actions/jobs" in a for argv in calls for a in argv)  # no log tail for a cancelled job


def test_a_cancelled_check_waits_for_the_checks_still_running(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5")
    node[0] = ci_pr([run_node("macos", conclusion="CANCELLED"), run_node("test", status="IN_PROGRESS", conclusion=None)])
    wait_cycle(rt)
    assert sent == [] and pr_watcher.ci_waits.waiting("c1", "o/r#5")
    node[0] = ci_pr([run_node("macos", conclusion="CANCELLED"), run_node("test")])
    wait_cycle(rt)
    assert sent[0][2].startswith("CI cancelled on o/r#5 at a1b2c3d: macos (")


def test_a_real_failure_beside_a_cancelled_check_reports_only_the_failure(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5")
    node[0] = ci_pr([run_node("macos", conclusion="CANCELLED"), run_node("test", conclusion="FAILURE")])
    wait_cycle(rt)
    assert sent[0][2].startswith("CI failed on o/r#5 at a1b2c3d: test (https://github.com/o/r/pull/5)")
    assert "macos" not in sent[0][2]


def test_a_skipped_or_neutral_check_counts_as_done(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5")
    node[0] = ci_pr([run_node("lint"), run_node("macos", conclusion="SKIPPED"), run_node("docs", conclusion="NEUTRAL")])
    wait_cycle(rt)
    assert sent[0][2] == "CI passed on o/r#5 at a1b2c3d: 3 checks (https://github.com/o/r/pull/5)"


def test_a_cancelled_check_sends_no_failed_checks_blocker(waits):
    rt, sent, prs, node, logs, calls = waits
    body = "https://d.example/view/c1"
    prs.append({**ci_pr([run_node("macos", status="IN_PROGRESS", conclusion=None)]), "body": body})
    cycle(rt)
    prs[:] = [{**ci_pr([run_node("macos", conclusion="CANCELLED")]), "body": body}]
    cycle(rt)
    assert sent == []  # without a wait
    pr_watcher.ci_waits.add("c1", "o/r#5")
    node[0] = prs[0]
    wait_cycle(rt)
    cycle(rt)
    assert [(n, k) for n, k, _ in sent] == [("c1", "github")]  # the wait's message, and no blocker after it
    assert sent[0][2].startswith("CI cancelled on ")


def test_a_commit_wait_reports_a_cancelled_check_with_the_commit_page(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r@main")
    node[1] = commit_node([run_node("image"), run_node("macos", conclusion="CANCELLED")])
    wait_cycle(rt)
    assert sent == [("c1", "github", "CI cancelled on o/r@main at c0ffee1: macos "
                                     "(https://github.com/o/r/commit/c0ffee1234)")]


def test_a_cancelled_wait_leaves_its_unreported_failures_to_the_blocker(waits):
    rt, sent, prs, node, logs, calls = waits
    body = "https://d.example/view/c1"
    prs.append({**ci_pr([run_node("test", status="IN_PROGRESS", conclusion=None)]), "body": body})
    cycle(rt)
    pr_watcher.ci_waits.add("c1", "o/r#5")
    prs[:] = [{**ci_pr([run_node("test", conclusion="FAILURE")]), "body": body}]
    cycle(rt)
    assert sent == []  # the wait will report it
    pr_watcher.ci_waits.cancel("c1")
    cycle(rt)
    assert [(n, k) for n, k, _ in sent] == [("c1", "blocker")]


def test_a_wait_on_another_sessions_pr_leaves_the_owners_blocker(waits):
    rt, sent, prs, node, logs, calls = waits
    body = "https://d.example/view/c1"
    prs.append({**ci_pr([run_node("test", status="IN_PROGRESS", conclusion=None)]), "body": body})
    cycle(rt)
    pr_watcher.ci_waits.add("c10", "o/r#5")
    node[0] = ci_pr([run_node("test", conclusion="FAILURE")])
    wait_cycle(rt)
    prs[:] = [{**node[0], "body": body}]
    cycle(rt)
    assert [(n, k) for n, k, _ in sent] == [("c10", "github"), ("c1", "blocker")]


def test_a_wait_cancelled_or_restarted_during_its_fetch_is_left_alone(waits, monkeypatch):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5")
    node[0] = ci_pr([run_node("test")])
    real = pr_watcher._fetch_pr

    async def restarting(ref, missing=None):
        pr_watcher.ci_waits.add("c1", "o/r#5", timeout=900)  # the agent restarts its wait meanwhile
        return await real(ref, missing)

    monkeypatch.setattr(pr_watcher, "_fetch_pr", restarting)
    wait_cycle(rt)
    [wait] = pr_watcher.ci_waits.listing("c1")
    assert sent == [] and wait["deadline"] - wait["since"] == 900


def test_a_wait_whose_message_cannot_be_delivered_stays(waits, monkeypatch):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5", now=1000)
    node[0] = ci_pr([run_node("test")])

    async def refuse(*args, **_):
        raise ValueError("c1 runs several agents; pick a pane")

    monkeypatch.setattr(pr_watcher.message_router, "_route", refuse)
    wait_cycle(rt, now=1000)
    assert pr_watcher.ci_waits.pending()
    wait_cycle(rt, now=1000 + pr_watcher.ci_waits.DEFAULT_TIMEOUT + pr_watcher.DELIVERY_GRACE)
    assert not pr_watcher.ci_waits.pending()  # given up long after its deadline


def test_two_panes_waiting_on_one_pr_are_each_woken(waits, monkeypatch):
    rt, sent, prs, node, logs, calls = waits
    routed = []

    async def route(rt_, sender, name, pane, kind, body, urgency=None, **_):
        routed.append((name, pane))

    monkeypatch.setattr(pr_watcher.message_router, "_route", route)
    pr_watcher.ci_waits.add("c1", "o/r#5", pane="1")
    pr_watcher.ci_waits.add("c1", "o/r#5", pane="2")
    node[0] = ci_pr([run_node("test")])
    wait_cycle(rt)
    assert sorted(routed) == [("c1", "1"), ("c1", "2")]


def test_a_wait_of_an_earlier_session_with_the_same_name_goes(waits):
    rt, sent, prs, node, logs, calls = waits
    store.update_meta("c10", {"uid": "new-uid"})
    pr_watcher.ci_waits.add("c10", "o/r#5", uid="old-uid")
    pr_watcher.ci_waits.add("c10", "o/r#6", uid="new-uid")
    node[0] = ci_pr([run_node("test", status="QUEUED", conclusion=None)])
    wait_cycle(rt)
    assert [w["ref"] for w in pr_watcher.ci_waits.listing("c10")] == ["o/r#6"]


def test_log_tails_go_to_the_first_actions_jobs_after_other_checks(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5")
    logs["8"] = "##[error]boom\n"
    external = [{"__typename": "StatusContext", "context": "ext%d" % i, "state": "FAILURE", "targetUrl": ""}
                for i in range(3)]
    node[0] = ci_pr(external + [run_node("test", conclusion="FAILURE", job=8)])
    wait_cycle(rt)
    assert sent[0][2].endswith("test: %s\n  ##[error]boom" % (JOB % 8))


def test_the_runtime_runs_one_ci_wait_poll_at_a_time(env):
    rt, sent, prs = env
    assert not rt._ci_wait_due()  # nothing pending
    pr_watcher.ci_waits.add("c1", "o/r#5")
    assert rt._ci_wait_due()

    async def running():
        rt._ci_wait_task = asyncio.ensure_future(asyncio.sleep(1))
        due = rt._ci_wait_due()
        rt._ci_wait_task.cancel()
        return due

    assert not asyncio.run(running())


def test_a_wait_message_is_urgent_even_where_github_messages_are_quiet(waits, monkeypatch):
    rt, sent, prs, node, logs, calls = waits
    urgencies = []

    async def route(rt_, sender, name, pane, kind, body, urgency=None, **_):
        urgencies.append(urgency)

    monkeypatch.setattr(pr_watcher.message_router, "_route", route)
    pr_watcher.ci_waits.add("c1", "o/r#5")
    node[0] = ci_pr([run_node("test")])
    wait_cycle(rt)
    assert urgencies == ["urgent"]


def test_a_timeout_under_a_minute_is_kept(env):
    wait = pr_watcher.ci_waits.add("c1", "o/r#5", timeout=10, now=1000)
    assert wait["deadline"] == 1010


def test_a_wait_on_a_pr_github_does_not_have_ends_at_once(waits, monkeypatch):
    rt, sent, prs, node, logs, calls = waits

    async def missing(argv, data=None, timeout=20):
        raise RuntimeError("gh: Could not resolve to a PullRequest with the number of 99.\n")

    monkeypatch.setattr(environments, "run", missing)
    pr_watcher.ci_waits.add("c1", "o/r#99")
    wait_cycle(rt)
    assert sent == [("c1", "github", "GitHub has no PR o/r#99 that devbox can read; stopped waiting for its CI "
                                     "(https://github.com/o/r/pull/99)")]


def test_a_job_log_is_read_without_the_escape_flag_on_an_older_gh(monkeypatch):
    tried = []

    async def old_gh(argv, data=None, timeout=20):
        tried.append(argv)
        if "--allow-escape-sequences" in argv:
            raise RuntimeError("unknown flag: --allow-escape-sequences")
        return b"x\tstill one line\n##[error]boom\n"

    monkeypatch.setattr(environments, "run_tail", lambda argv, limit, timeout=20: old_gh(argv))
    tail = asyncio.run(pr_watcher._job_log(JOB % 3))
    assert tail == "  x\tstill one line\n  ##[error]boom" and len(tried) == 2  # tabs in the raw log are kept
    assert tried[1] == ["gh", "api", "repos/o/r/actions/jobs/3/logs"]


def test_pr_for_prefers_an_open_pr_over_a_closed_one(env):
    state = {"o/r#1": {"session": "c1", "merged": False, "lifecycle": "ready"},
             "o/r#2": {"session": "c1", "merged": False, "lifecycle": "closed"}}
    Path(store.state_dir()).mkdir(parents=True, exist_ok=True)
    pr_watcher._state_path().write_text(json.dumps(state))
    assert pr_watcher.pr_for("c1") == "o/r#1"
    state["o/r#1"]["lifecycle"] = "merged"
    state["o/r#1"]["merged"] = True
    state["o/r#3"] = {"session": "c1", "merged": False, "lifecycle": "draft"}
    pr_watcher._state_path().write_text(json.dumps(state))
    assert pr_watcher.pr_for("c1") == "o/r#3"


def test_closing_issue_dependencies_come_from_the_same_query():
    assert "blockedBy(first: 10)" in pr_watcher.PR_FIELDS and "blocking(first: 10)" in pr_watcher.PR_FIELDS
    nodes = json.loads((Path(__file__).resolve().parents[2] / "fixtures/pr_status_graphql.json").read_text())["data"]["search"]["nodes"]
    pr = next(n for n in nodes if n.get("closingIssuesReferences", {}).get("nodes"))
    closing = pr["closingIssuesReferences"]["nodes"][0]
    assert pr_watcher.summary(pr)["issue"]["links"] == []
    closing["blocking"] = {"nodes": [{"number": 30, "repository": {"nameWithOwner": "acme/web"}}]}
    closing["blockedBy"] = {"nodes": [{"number": 3, "repository": {"nameWithOwner": "acme/billing"}}, {"number": None}]}
    assert pr_watcher.summary(pr)["issue"]["links"] == [{"type": "blocks", "key": "acme/web#30"}, {"type": "blocked_by", "key": "acme/billing#3"}]


def test_the_closing_issues_epic_comes_from_its_sub_issue_parent():
    assert "parent { number title url repository { nameWithOwner } }" in pr_watcher.PR_FIELDS
    nodes = json.loads((Path(__file__).resolve().parents[2] / "fixtures/pr_status_graphql.json").read_text())["data"]["search"]["nodes"]
    pr = next(n for n in nodes if n.get("closingIssuesReferences", {}).get("nodes"))
    closing = pr["closingIssuesReferences"]["nodes"][0]
    assert pr_watcher.summary(pr)["issue"]["parent"] is None
    assert "parent" not in work_items.resolve({}, pr_watcher.summary(pr), "")
    closing["parent"] = {"number": 7, "title": "Billing epic", "url": "https://github.com/acme/billing/issues/7",
                         "repository": {"nameWithOwner": "acme/billing"}}
    epic = {"provider": "github", "key": "acme/billing#7", "title": "Billing epic", "url": "https://github.com/acme/billing/issues/7"}
    assert pr_watcher.summary(pr)["issue"]["parent"] == epic
    assert work_items.resolve({}, pr_watcher.summary(pr), "")["parent"] == epic
    stored = work_items.item("github", "#%d" % closing["number"])
    assert work_items.resolve(stored, pr_watcher.summary(pr), "")["parent"] == epic  # a stored item gets it too

def test_a_job_log_is_read_only_at_its_end():
    argv = [sys.executable, "-c", "import sys; sys.stdout.write('x' * 1000000 + 'THE END')"]
    out = asyncio.run(environments.run_tail(argv, 1000))
    assert len(out) == 1000 and out.endswith(b"THE END")


def test_a_wait_with_no_uid_or_a_replaced_uid_goes(waits):
    rt, sent, prs, node, logs, calls = waits
    uid = store.ensure_uid("c1", create=True)
    pr_watcher.ci_waits.add("c1", "o/r#5", uid="")
    pr_watcher.ci_waits.add("c1", "o/r#6", uid="other")
    pr_watcher.ci_waits.add("c1", "o/r#7", uid=uid)
    node[0] = ci_pr([run_node("test", status="QUEUED", conclusion=None)])
    wait_cycle(rt)
    assert [w["ref"] for w in pr_watcher.ci_waits.listing("c1")] == ["o/r#7"]


def test_a_session_recreated_during_the_fetches_gets_no_message(waits, monkeypatch):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5")
    node[0] = ci_pr([run_node("test")])
    real = environments.run

    async def recreate(argv, data=None, timeout=20):
        store.update_meta("c1", {"uid": "recreated"})  # killed and made again while the poll runs
        return await real(argv, data, timeout)

    monkeypatch.setattr(environments, "run", recreate)
    wait_cycle(rt)
    assert sent == []


def test_killing_a_session_drops_its_waits(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5")
    pr_watcher.ci_waits.add("c10", "o/r#5")
    pr_watcher.ci_waits.drop_session("c1")
    assert not pr_watcher.ci_waits.listing("c1") and pr_watcher.ci_waits.listing("c10")


def test_the_default_pr_is_not_a_predecessors(env):
    Path(store.state_dir()).mkdir(parents=True, exist_ok=True)
    pr_watcher._state_path().write_text(json.dumps({"o/r#1": {"session": "c1", "merged": False, "lifecycle": "ready",
                                                              "uid": "old"}}))
    assert pr_watcher.pr_for("c1", "old") == "o/r#1" and pr_watcher.pr_for("c1", "new") is None
    state = json.loads(pr_watcher._state_path().read_text())
    state["o/r#1"]["uid"] = ""  # recorded before the session had a uid
    pr_watcher._state_path().write_text(json.dumps(state))
    assert pr_watcher.pr_for("c1", "new") is None


def test_an_expired_wait_ends_though_other_fetches_never_finish(waits, monkeypatch):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#6", timeout=10, now=1000)
    pr_watcher.ci_waits.add("c1", "o/r#5", now=1000)

    async def hang(argv, data=None, timeout=20):
        await asyncio.sleep(60)

    monkeypatch.setattr(environments, "run", hang)
    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(asyncio.wait_for(pr_watcher.wait_cycle(rt, now=1100), 0.3))
    assert [m[2][:12] for m in sent] == ["Stopped wait"]
    assert [w["ref"] for w in pr_watcher.ci_waits.listing("c1")] == ["o/r#5"]


def test_a_fetched_wait_ends_when_a_slow_one_is_cut_off(waits, monkeypatch):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5")
    pr_watcher.ci_waits.add("c1", "o/r#6")
    real = environments.run

    async def slow_six(argv, data=None, timeout=20):
        if "number=6" in argv:
            await asyncio.sleep(60)
        return await real(argv, data, timeout)

    monkeypatch.setattr(environments, "run", slow_six)
    node[0] = ci_pr([run_node("test")])
    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(asyncio.wait_for(pr_watcher.wait_cycle(rt), 0.5))
    assert [m[2][:9] for m in sent] == ["CI passed"]


def test_a_failed_delivery_retries_the_first_outcome(waits, monkeypatch):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5")
    down = [True]

    async def route(rt_, sender, name, pane, kind, body, urgency=None, **_):
        if down[0]:
            raise ValueError("pane gone")
        sent.append((name, kind, body))

    monkeypatch.setattr(pr_watcher.message_router, "_route", route)
    node[0] = ci_pr([run_node("test", conclusion="FAILURE")])
    wait_cycle(rt)
    assert sent == [] and pr_watcher.ci_waits.pending()
    down[0] = False
    node[0] = ci_pr([run_node("test")])  # a rerun passed meanwhile
    wait_cycle(rt)
    assert [m[2][:9] for m in sent] == ["CI failed"]


def test_a_recovered_check_that_fails_again_at_the_same_sha_is_news(env):
    ci_waits = pr_watcher.ci_waits
    ci_waits.mark_told("o/r#5", "abc", ["test"])
    ci_waits.settle_told("o/r#5", "abc", ["test"], time.time() + 1)
    assert ci_waits.told("o/r#5", "abc") == ["test"]
    ci_waits.settle_told("o/r#5", "abc", [], time.time() + 1)  # the rerun is running: the check no longer fails
    assert ci_waits.told("o/r#5", "abc") == []


def test_a_closed_pr_with_failed_checks_marks_nothing_told(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5")
    node[0] = {**ci_pr([run_node("test", conclusion="FAILURE")]), "state": "CLOSED"}
    Path(store.state_dir()).mkdir(parents=True, exist_ok=True)
    pr_watcher._state_path().write_text(json.dumps({"o/r#5": {"session": "c1"}}))
    wait_cycle(rt)
    assert sent and sent[0][2].startswith("o/r#5 was closed")
    assert pr_watcher.ci_waits.told("o/r#5", "a1b2c3d4") == []


def test_an_older_reading_does_not_prune_a_newer_told_record(env):
    ci_waits = pr_watcher.ci_waits
    ci_waits.mark_told("o/r#5", "abc", ["test"])
    ci_waits.settle_told("o/r#5", "abc", [], time.time() - 60)  # read before the wait reported it
    assert ci_waits.told("o/r#5", "abc") == ["test"]


def test_waits_stay_while_a_session_uid_cannot_be_read(waits, monkeypatch):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5")
    node[0] = ci_pr([run_node("test")])

    def broken(name, create=False):
        raise OSError("locked")

    monkeypatch.setattr(store, "ensure_uid", broken)
    wait_cycle(rt)
    assert sent == [] and pr_watcher.ci_waits.pending()


def test_a_retried_failure_marks_its_checks_told(waits, monkeypatch):
    rt, sent, prs, node, logs, calls = waits
    Path(store.state_dir()).mkdir(parents=True, exist_ok=True)
    pr_watcher._state_path().write_text(json.dumps({"o/r#5": {"session": "c1"}}))
    pr_watcher.ci_waits.add("c1", "o/r#5")
    down = [True]

    async def route(rt_, sender, name, pane, kind, body, urgency=None, **_):
        if down[0]:
            raise ValueError("pane gone")
        sent.append((name, kind, body))

    monkeypatch.setattr(pr_watcher.message_router, "_route", route)
    node[0] = ci_pr([run_node("test", conclusion="FAILURE")])
    wait_cycle(rt)
    down[0] = False
    wait_cycle(rt)
    assert sent and pr_watcher.ci_waits.told("o/r#5", "a1b2c3d4") == ["test"]


def test_failed_targets_read_their_logs_under_the_fetch_gate(waits, monkeypatch):
    rt, sent, prs, node, logs, calls = waits
    for n in range(6, 12):
        pr_watcher.ci_waits.add("c1", "o/r#%d" % n)
    active = peak = 0
    real = environments.run

    async def counted(argv, data=None, timeout=20):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(.02)
        try:
            return await real(argv, data, timeout)
        finally:
            active -= 1

    monkeypatch.setattr(environments, "run", counted)
    node[0] = ci_pr([run_node("test", conclusion="FAILURE", job=1)])
    logs["1"] = "##[error]boom"
    wait_cycle(rt)
    assert peak <= pr_watcher.FETCH_CONCURRENCY


def test_a_child_filling_stderr_does_not_stall_the_tail():
    argv = [sys.executable, "-c", "import sys; sys.stderr.write('e' * 1000000); sys.stdout.write('ok')"]
    assert asyncio.run(asyncio.wait_for(environments.run_tail(argv, 100), 10)) == b"ok"


def test_a_child_that_keeps_writing_is_cut_off_at_the_timeout():
    argv = [sys.executable, "-c", "import sys\nwhile True: sys.stdout.write('x' * 65536); sys.stdout.flush()"]

    async def go():
        with pytest.raises(asyncio.TimeoutError):
            await environments.run_tail(argv, 100, timeout=.5)

    asyncio.run(asyncio.wait_for(go(), 10))


def test_a_retried_failure_the_watcher_saw_recover_is_not_told(env):
    ci_waits = pr_watcher.ci_waits
    reported_at = time.time()
    ci_waits.settle_told("o/r#5", "abc", [], reported_at + 1)  # the watcher read the check passing again
    ci_waits.mark_told("o/r#5", "abc", ["test"], reported_at)  # the retry then delivers the old failure
    assert ci_waits.told("o/r#5", "abc") == []


def test_a_cycle_cut_off_by_its_budget_resumes_with_the_targets_it_never_reached(waits, monkeypatch):
    rt, sent, prs, node, logs, calls = waits
    monkeypatch.setattr(pr_watcher, "FETCH_CONCURRENCY", 1)
    monkeypatch.setattr(pr_watcher, "_polled", {})
    for n in range(5, 9):
        pr_watcher.ci_waits.add("c1", "o/r#%d" % n)
    started = []

    async def slow(argv, data=None, timeout=20):
        started.append(next(a for a in argv if a.startswith("number=")))
        await asyncio.sleep(60)

    monkeypatch.setattr(environments, "run", slow)
    for _ in range(2):
        with pytest.raises(asyncio.TimeoutError):
            asyncio.run(asyncio.wait_for(pr_watcher.wait_cycle(rt), 0.3))
    assert started == ["number=5", "number=6"]


# --- devbox watch: PRs and workflow runs ---------------------------------------

def gh_run(run_id, status="in_progress", conclusion="", created_at=NOW, updated_at=NOW, branch="v1.4.0"):
    return {"databaseId": run_id, "status": status, "conclusion": conclusion, "createdAt": created_at,
            "startedAt": created_at, "updatedAt": updated_at, "url": "https://github.com/o/r/actions/runs/%d" % run_id,
            "displayTitle": "Release", "headBranch": branch, "workflowName": "release"}


def watch_run(session="c1", **extra):
    return pr_watcher.ci_waits.add(session, "o/r", watch="run", until="completed", workflow="release",
                                   branch="v1.4.0", **extra)


def test_a_merged_watch_ends_on_the_merge_with_its_merge_commit(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("pm", "o/r#5", watch="pr", until="merged")
    node[0] = ci_pr([run_node("test", conclusion="FAILURE")])
    wait_cycle(rt)
    assert sent == [] and pr_watcher.ci_waits.pending()  # red CI is not what it waits for
    node[0] = {**ci_pr([]), "merged": True, "state": "MERGED", "mergeCommit": {"oid": "f00dfeed"}}
    wait_cycle(rt)
    wait_cycle(rt)
    assert sent == [("pm", "github", "o/r#5 merged; `devbox wait-ci o/r@f00dfeed` waits for the CI of its merge "
                                     "commit (https://github.com/o/r/pull/5)")]
    assert not pr_watcher.ci_waits.pending()


def test_a_merged_watch_ends_when_the_pr_closes_unmerged(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("pm", "o/r#5", watch="pr", until="merged")
    node[0] = {**ci_pr([]), "state": "CLOSED"}
    wait_cycle(rt)
    assert sent == [("pm", "github", "o/r#5 was closed without merging (https://github.com/o/r/pull/5)")]


def test_a_merged_watch_that_times_out_says_the_pr_is_open(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("pm", "o/r#5", timeout=3600, now=1000, watch="pr", until="merged")
    node[0] = ci_pr([run_node("test")])
    wait_cycle(rt, now=4600)
    assert sent == [("pm", "github", "Stopped watching o/r#5 for a merge after 1h; it is still open "
                                     "(https://github.com/o/r/pull/5)")]


def test_a_green_watch_waits_through_red_and_a_push_then_ends_on_a_pass(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("pm", "o/r#5", watch="pr", until="green")
    node[0] = ci_pr([run_node("test", conclusion="FAILURE")], sha="aaaaaaa1")
    wait_cycle(rt)
    assert sent == []
    node[0] = ci_pr([run_node("test")], sha="bbbbbbb2")
    wait_cycle(rt)
    assert sent == [("pm", "github", "CI passed on o/r#5 at bbbbbbb: 1 checks (https://github.com/o/r/pull/5)")]


def test_a_green_watch_that_times_out_on_red_says_so(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("pm", "o/r#5", timeout=3600, now=1000, watch="pr", until="green")
    node[0] = ci_pr([run_node("test", conclusion="FAILURE")])
    wait_cycle(rt, now=2000)
    wait_cycle(rt, now=4600)  # past its deadline: no read, the last one's verdict
    assert sent == [("pm", "github", "Stopped waiting for green CI on o/r#5 after 1h; CI failed at a1b2c3d: test "
                                     "(https://github.com/o/r/pull/5)")]


def test_a_red_watch_ignores_a_pass_and_ends_on_a_failure_with_its_log(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("pm", "o/r#5", watch="pr", until="red")
    node[0] = ci_pr([run_node("test")], sha="aaaaaaa1")
    wait_cycle(rt)
    assert sent == [] and pr_watcher.ci_waits.pending()
    logs["9"] = "2026-12-21T10:00:01.0000000Z E   assert 1 == 2\n"
    node[0] = ci_pr([run_node("test", conclusion="FAILURE", job=9)], sha="bbbbbbb2")
    wait_cycle(rt)
    [(name, kind, body)] = sent
    assert body.startswith("CI failed on o/r#5 at bbbbbbb: test") and "assert 1 == 2" in body


def test_only_a_ci_or_red_watch_stands_in_for_the_owners_failed_checks_blocker(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5", watch="pr", until="merged")
    pr_watcher.ci_waits.add("c1", "o/r#5", watch="pr", until="green")
    assert not pr_watcher.ci_waits.waiting("c1", "o/r#5")
    pr_watcher.ci_waits.add("c1", "o/r#5", watch="pr", until="red")
    assert pr_watcher.ci_waits.waiting("c1", "o/r#5")


def test_a_watch_and_a_wait_ci_on_one_pr_are_separate_and_wait_ci_cancels_only_its_own(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("c1", "o/r#5")
    pr_watcher.ci_waits.add("c1", "o/r#5", watch="pr", until="merged")
    assert [w["ref"] for w in pr_watcher.ci_waits.listing("c1")] == ["o/r#5"]
    assert len(pr_watcher.ci_waits.listing("c1", everything=True)) == 2
    assert pr_watcher.ci_waits.cancel("c1") == ["o/r#5"]
    [left] = pr_watcher.ci_waits.listing("c1", everything=True)
    assert left["until"] == "merged"
    assert pr_watcher.ci_waits.cancel_ids("c1", [left["id"]]) == [left]
    assert not pr_watcher.ci_waits.pending()


def test_a_merge_watch_shows_waiting_on_not_a_ci_wait_and_a_run_watch_neither(waits):
    from devbox.runtime import status_hub
    pr_watcher.ci_waits.add("c1", "o/r#5", watch="pr", until="merged")
    watch_run("c10")
    now = time.time()
    shown = status_hub._wait_nodes(now)
    assert shown["c1"] == {"holding": True, "waiting_on": {"ref": "o/r#5", "kind": "pr", "since": shown["c1"]["waiting_on"]["since"]}}
    assert shown["c10"] == {"holding": True}  # a run watch shows nothing but still holds
    pr_watcher.ci_waits.add("c1", "o/r#5", watch="pr", until="green")
    assert status_hub._wait_nodes(now)["c1"]["ci_wait"]["ref"] == "o/r#5"


def test_a_run_watch_pins_the_running_run_and_ends_when_it_completes(waits):
    rt, sent, prs, node, logs, calls = waits
    rt.runs = [gh_run(81234, created_at="2026-12-23T14:00:00Z"),
               gh_run(81200, status="completed", conclusion="success", created_at=EARLIER)]
    watch_run()
    wait_cycle(rt)
    assert sent == [] and pr_watcher.ci_waits.listing("c1", everything=True)[0]["run_id"] == 81234
    assert calls[-1][:3] == ["gh", "run", "list"] and calls[-1][-2:] == ["--branch", "v1.4.0"]
    rt.runs[0] = gh_run(81234, status="completed", conclusion="success", created_at="2026-12-23T14:00:00Z",
                        updated_at="2026-12-23T14:21:00Z")
    wait_cycle(rt)
    assert calls[-1][:4] == ["gh", "run", "view", "81234"]
    assert sent == [("c1", "github", "release run 81234 on v1.4.0 succeeded in 21m "
                                     "(https://github.com/o/r/actions/runs/81234)")]
    assert not pr_watcher.ci_waits.pending()


def test_a_run_watch_waits_for_a_new_run_instead_of_an_old_completed_one(waits):
    rt, sent, prs, node, logs, calls = waits
    rt.runs = [gh_run(81200, status="completed", conclusion="success", created_at=EARLIER)]
    watch_run(timeout=3600, now=time.time())
    wait_cycle(rt)
    assert sent == [] and "run_id" not in pr_watcher.ci_waits.listing("c1", everything=True)[0]
    rt.runs.insert(0, gh_run(81300, status="completed", conclusion="failure", created_at=NOW, updated_at=NOW))
    wait_cycle(rt)
    assert sent == [("c1", "github", "release run 81300 on v1.4.0 failed after 0s "
                                     "(https://github.com/o/r/actions/runs/81300); "
                                     "`gh run view 81300 -R o/r --log-failed` shows why")]


def test_a_run_watch_that_times_out_with_no_run_says_so(waits):
    rt, sent, prs, node, logs, calls = waits
    watch_run(timeout=3600, now=1000)
    wait_cycle(rt, now=4600)
    assert sent == [("c1", "github", "Stopped watching the release run on v1.4.0 in o/r after 1h: no run started "
                                     "(https://github.com/o/r/actions)")]


def test_a_watch_survives_a_gateway_restart_and_sends_one_message(waits):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.ci_waits.add("pm", "o/r#5", watch="pr", until="merged")
    node[0] = ci_pr([])
    wait_cycle(rt)
    restarted = runtime.Runtime()
    restarted.sessions.update(rt.sessions)
    node[0] = {**ci_pr([]), "merged": True, "state": "MERGED"}
    wait_cycle(restarted)
    wait_cycle(restarted)
    assert [body for _, _, body in sent] == ["o/r#5 merged (https://github.com/o/r/pull/5)"]



def watch_op(rt, session, **args):
    return asyncio.run(rt.operation(session, "watch", args))


def test_the_watch_operation_starts_lists_and_cancels_pr_and_run_watches(waits):
    rt, sent, prs, node, logs, calls = waits
    store.update_meta("c10", {"prs": ["o/r#4"]})
    pr = watch_op(rt, "c10", what="pr", until="merged", pane="1")["watch"]
    assert (pr["ref"], pr["watch"], pr["until"], pr["pane"], pr["uid"]) == ("o/r#4", "pr", "merged", "1", store.ensure_uid("c10"))
    assert watch_op(rt, "c10", what="pr", target="7", until="green")["watch"]["ref"] == "o/r#7"
    run = watch_op(rt, "c10", what="run", target="o/r", workflow="release", ref="v1.4.0", until="completed",
                   timeout=600)["watch"]
    assert (run["workflow"], run["branch"], run["deadline"] - run["since"]) == ("release", "v1.4.0", 600)
    assert [w["id"] for w in watch_op(rt, "c10", action="list")["watches"]][-1] == run["id"]
    assert [w["id"] for w in watch_op(rt, "c10", action="cancel", ids=[run["id"]])["cancelled"]] == [run["id"]]
    assert len(watch_op(rt, "c10", action="cancel")["cancelled"]) == 2
    assert watch_op(rt, "c10", action="list") == {"watches": []}


@pytest.mark.parametrize("args, error", [
    ({"what": "pr", "target": "o/r@main", "until": "merged"}, "watch pr takes a PR"),
    ({"what": "pr", "target": "o/r#5", "until": "completed"}, "--until merged|green|red"),
    ({"what": "run", "target": "o/r", "until": "merged", "workflow": "ci"}, "--until completed"),
    ({"what": "run", "target": "nope", "until": "completed", "workflow": "ci"}, "owner/repo"),
    ({"what": "run", "target": "o/r", "until": "completed"}, "needs --workflow"),
    ({"what": "tree", "target": "c1", "until": "finished"}, "watch child, pr or run"),
    ({"what": "child", "target": "c1", "until": "finished"}, "c1 is not a live descendant of c10"),
    ({"what": "child", "target": "c10", "until": "finished"}, "one of your child sessions"),
    ({"what": "child", "target": "c1", "until": "merged"}, "--until finished|asks|ended"),
    ({"action": "remove"}, "action must be"),
])
def test_the_watch_operation_refuses_what_it_cannot_watch(waits, args, error):
    rt, sent, prs, node, logs, calls = waits
    with pytest.raises(ValueError, match=re.escape(error)):
        watch_op(rt, "c10", **args)
    assert not pr_watcher.ci_waits.listing("c10", everything=True)


def test_a_run_watch_on_an_unknown_workflow_is_refused_with_ghs_reason(waits):
    rt, sent, prs, node, logs, calls = waits
    rt.runs = None
    with pytest.raises(ValueError, match="cannot list the nope runs of o/r: could not find any workflows named nope"):
        watch_op(rt, "c10", what="run", target="o/r", workflow="nope", until="completed")


def test_a_watch_is_refused_while_gh_is_logged_out(waits, monkeypatch):
    rt, sent, prs, node, logs, calls = waits
    pr_watcher.github_health.note("api", RuntimeError(LOGGED_OUT))
    with pytest.raises(ValueError, match="devbox cannot read GitHub"):
        watch_op(rt, "c10", what="pr", target="o/r#5", until="merged")


# --- automatic child reports: a PR ready with green checks reports its child finished ---


def checked(pr, state):
    pr["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["state"] = state
    return pr


def finished_events():
    return [(e["child"], e["ref"], e["sha"]) for e in events.read("pm", "child_finished")]


def test_a_pr_ready_with_green_checks_reports_its_child_finished_once_per_head(env):
    rt, sent, prs = env
    body = "https://d.example/view/c1"
    for pr in (make_pr(body, isDraft=True, created_at=NOW), checked(make_pr(body, isDraft=True, created_at=NOW), "SUCCESS"),
               checked(make_pr(body, created_at=NOW), "PENDING")):
        prs[:] = [pr]
        cycle(rt)
    assert finished_events() == []  # a draft, even green, and a ready PR with checks running are not finished
    prs[:] = [checked(make_pr(body, created_at=NOW), "SUCCESS")]
    cycle(rt)
    cycle(rt)
    assert finished_events() == [("c1", "o/r#5", "a1")]
    [record] = events.read("pm", "child_finished")
    assert record["url"] == "https://github.com/o/r/pull/5" and "child_uid" in record
    assert events.read("c1", "child_finished") == []  # the parent's report only
    assert sent == []  # and no message to anyone


def test_a_rerun_of_the_same_head_says_nothing_and_a_new_green_head_reports_again(env):
    rt, sent, prs = env
    body = "https://d.example/view/c1"
    for state, sha in (("SUCCESS", "a1"), ("FAILURE", "a1"), ("SUCCESS", "a1"), ("PENDING", "b2"), ("SUCCESS", "b2")):
        prs[:] = [checked(make_pr(body, sha=sha, created_at=NOW), state)]
        cycle(rt)
    assert finished_events() == [("c1", "o/r#5", "a1"), ("c1", "o/r#5", "b2")]


def test_state_from_before_finished_reports_seeds_silently(env):
    rt, sent, prs = env
    body = "https://d.example/view/c1"
    prs.append(checked(make_pr(body, created_at=NOW), "SUCCESS"))
    cycle(rt)
    events_before = finished_events()
    state = json.loads(pr_watcher._state_path().read_text())
    for value in state.values():
        del value["finished"]  # state written by an older watcher
    pr_watcher._state_path().write_text(json.dumps(state))
    prs[:] = [checked(make_pr(body, sha="b2", created_at=NOW), "SUCCESS")]
    cycle(rt)
    assert finished_events() == events_before  # seeded, not replayed
    prs[:] = [checked(make_pr(body, sha="c3", created_at=NOW), "SUCCESS")]
    cycle(rt)
    assert finished_events()[-1] == ("c1", "o/r#5", "c3")


def test_an_old_green_pr_or_a_parentless_child_reports_nothing(env):
    rt, sent, prs = env
    prs.append(checked(make_pr("https://d.example/view/c1"), "SUCCESS"))  # opened before the watcher started
    prs.append(dict(checked(make_pr("https://d.example/view/c10", created_at=NOW), "SUCCESS"), number=6))
    cycle(rt)
    assert finished_events() == []


def test_a_child_that_opens_readies_and_greens_a_pr_reaches_its_pm_as_one_finished_line(env, monkeypatch, tmp_path):
    from devbox.messaging import messages
    monkeypatch.setenv("DEVBOX_CONFIG", str(tmp_path / "config.toml"))  # the wake filter on, its default
    rt, sent, prs = env
    start = time.time()
    Path(store.session_dir("pm")).mkdir(parents=True, exist_ok=True)
    messages._set_digest_cursor("pm", start - 1, None)
    body = "https://d.example/view/c1"
    for pr in (make_pr(body, isDraft=True, created_at=NOW), checked(make_pr(body, created_at=NOW), "PENDING"),
               checked(make_pr(body, created_at=NOW), "SUCCESS")):
        prs[:] = [pr]
        cycle(rt)
    assert pr_events("pm") == [(None, "draft"), ("draft", "ready")] and finished_events() == [("c1", "o/r#5", "a1")]
    assert sent == [] and messages.inbox("pm") == []  # nobody sent a message
    wake, urgent, _, _ = messages.digest_due("pm", now=start + messages.rollup_after() + 5, since=start - 1)
    assert urgent and wake.startswith("finished: c1 o/r#5 https://github.com/o/r/pull/5 (rolled up over")
    assert " · " not in wake  # the PR's own line (one per PR: where it stands) folds into the finished one


# --- listed PRs: a PR set with `devbox session set --pr` logs like one the search found ---


def test_a_listed_pr_by_someone_else_reaches_its_pm_as_pr_and_finished_records(env, monkeypatch):
    rt, sent, prs = env
    store.update_meta("c1", {"prs": ["acme/api#7"]})
    serve_listed(monkeypatch, listed_pr(isDraft=True))
    cycle(rt)
    serve_listed(monkeypatch, checked(listed_pr(), "SUCCESS"))
    cycle(rt)
    cycle(rt)
    assert [(e["child"], e["ref"], e["from"], e["to"]) for e in events.read("pm", "pr")] == [
        ("c1", "acme/api#7", None, "draft"), ("c1", "acme/api#7", "draft", "ready")]
    assert [(e["ref"], e["to"]) for e in events.read("c1", "pr")] == [("acme/api#7", "draft"), ("acme/api#7", "ready")]
    assert finished_events() == [("c1", "acme/api#7", "a1")]
    assert sent == []


def test_a_listed_pr_opened_before_the_watcher_started_seeds_silently(env, monkeypatch):
    rt, sent, prs = env
    store.update_meta("c1", {"prs": ["acme/api#7"]})
    serve_listed(monkeypatch, checked(listed_pr(createdAt=EARLIER), "SUCCESS"))
    cycle(rt)
    assert events.read("pm", "pr") == [] and finished_events() == []


def test_a_pr_the_search_returned_and_a_session_lists_logs_once(env, monkeypatch):
    rt, sent, prs = env
    prs.append(make_pr("https://d.example/view/c1", isDraft=True, created_at=NOW))
    store.update_meta("c1", {"prs": ["o/r#5"]})
    serve_listed(monkeypatch, make_pr("https://d.example/view/c1", isDraft=True, created_at=NOW))
    cycle(rt)
    assert pr_events("pm") == [(None, "draft")]


def test_a_pr_two_sessions_list_is_handled_once(env, monkeypatch):
    rt, sent, prs = env
    store.update_meta("c1", {"prs": ["acme/api#7"]})
    store.update_meta("c10", {"prs": ["acme/api#7"], "parent": "pm"})
    serve_listed(monkeypatch, listed_pr(isDraft=True))
    cycle(rt)
    [record] = events.read("pm", "pr")
    assert record["child"] in ("c1", "c10")
    state = json.loads(pr_watcher._state_path().read_text())
    assert state["acme/api#7"]["session"] == record["child"]


def test_the_merge_policy_never_runs_on_a_listed_pr(env, monkeypatch):
    rt, sent, prs = env
    store.update_meta("c1", {"prs": ["acme/api#7"]})
    serve_listed(monkeypatch, checked(listed_pr(), "SUCCESS"))

    async def refuse(*args):
        raise AssertionError("the policy ran on a listed PR")

    monkeypatch.setattr(pr_watcher, "_apply_policy", refuse)
    cycle(rt)
    assert "merge" not in json.loads(pr_watcher._state_path().read_text())["acme/api#7"]


# --- merge on the PM's OK -------------------------------------------------------

HEAD, PUSHED = "a1b2c3d4e5f6", "f6e5d4c3b2a1"


@pytest.fixture
def pm_ok(merges, monkeypatch):
    """A green, merge-ready PR of c1 under the merge-on-pm-ok policy, already seen by the watcher."""
    rt, prs, calls, refuse = merges
    store.update_meta("pm", {"merge_policy": "merge-on-pm-ok"})
    prs.append(ready_pr(HEAD, viewerDidAuthor=True, baseRefName="main"))

    async def fetch(ref, missing=None):
        return prs[0], None

    monkeypatch.setattr(pr_watcher, "_fetch_pr", fetch)
    cycle(rt)
    return rt, prs, calls, refuse, "%s#%d" % (prs[0]["repository"]["nameWithOwner"], prs[0]["number"])


def give(rt, caller, **args):
    return asyncio.run(rt.operation(caller, "merge-ok", args))


def push(prs):
    prs[0]["commits"]["nodes"][0]["commit"]["oid"] = PUSHED


def test_a_green_pr_waits_for_the_ok_then_merges_that_commit_and_logs_who_gave_it(pm_ok):
    rt, prs, calls, _, ref = pm_ok
    cycle(rt)
    assert calls == []
    assert give(rt, "pm", pr=ref.upper(), sha=HEAD[:7]) == {"pr": ref, "sha": HEAD, "base": "main", "ok": True}
    cycle(rt)
    cycle(rt)
    assert len(calls) == 1 and calls[0][-2:] == ["--match-head-commit", HEAD]
    assert merge_events("pm") == [("merged", "merged after pm's OK on a1b2c3d")]
    merged = events.read("pm", "pr_merge")[0]
    assert (merged["approved_by"], merged["approved_sha"]) == ("pm", HEAD)
    assert [(e["action"], e["by"], e["sha"]) for e in events.read("c1", "pr_ok")] == [("given", "pm", HEAD)]


def test_a_push_after_the_ok_waits_for_a_new_one(pm_ok):
    rt, prs, calls, _, ref = pm_ok
    give(rt, "pm", pr=ref, sha=HEAD)
    push(prs)
    cycle(rt)
    assert calls == []
    with pytest.raises(ValueError, match="head of"):
        give(rt, "pm", pr=ref, sha=HEAD)  # the commit reviewed before the push
    give(rt, "pm", pr=ref, sha=PUSHED)
    cycle(rt)
    assert [c[-1] for c in calls] == [PUSHED]


def test_a_revoked_ok_merges_nothing(pm_ok):
    rt, prs, calls, _, ref = pm_ok
    give(rt, "pm", pr=ref, sha=HEAD)
    assert give(rt, "pm", pr=ref, revoke=True)["ok"] is False
    cycle(rt)
    assert calls == []
    with pytest.raises(ValueError, match="no OK"):
        give(rt, "pm", pr=ref, revoke=True)


def test_a_new_ok_earns_one_more_try_after_a_refused_merge(pm_ok):
    rt, prs, calls, refuse, ref = pm_ok
    refuse.append(True)
    give(rt, "pm", pr=ref, sha=HEAD)
    cycle(rt)
    cycle(rt)
    assert len(calls) == 1
    give(rt, "pm", pr=ref, sha=HEAD)
    cycle(rt)
    assert len(calls) == 2


@pytest.mark.parametrize("caller", ["c1", "c10"])
def test_only_the_direct_parent_gives_the_ok(pm_ok, caller):
    rt, prs, calls, _, ref = pm_ok
    store.update_meta(caller, {"merge_policy": "merge-on-pm-ok"})
    with pytest.raises(ValueError, match="not your direct child"):
        give(rt, caller, pr=ref, sha=HEAD)


def test_a_grandparent_cannot_give_the_ok(pm_ok):
    rt, prs, calls, _, ref = pm_ok
    (Path(store.session_dir("pm")) / "meta.json").write_text(
        json.dumps({**store.read_meta("pm"), "parent": "c10", "parent_uid": ""}))
    store.update_meta("c10", {"merge_policy": "merge-on-pm-ok"})
    with pytest.raises(ValueError, match="not your direct child"):
        give(rt, "c10", pr=ref, sha=HEAD)


def test_an_ok_is_refused_when_it_could_not_count(pm_ok):
    rt, prs, calls, _, ref = pm_ok
    for args, why in (({"pr": ref}, "--sha"), ({"pr": ref, "sha": "a1b2"}, "--sha"),
                      ({"pr": "acme/none#1", "sha": HEAD}, "has not matched")):
        with pytest.raises(ValueError, match=why):
            give(rt, "pm", **args)
    prs[0]["viewerDidAuthor"] = False
    with pytest.raises(ValueError, match="own GitHub login"):
        give(rt, "pm", pr=ref, sha=HEAD)
    store.update_meta("pm", {"merge_policy": "merge-when-ready"})
    with pytest.raises(ValueError, match="merge policy"):
        give(rt, "pm", pr=ref, sha=HEAD)


@pytest.mark.parametrize("name", ["pm", "c1"])
def test_an_ok_does_not_outlive_either_session(pm_ok, name):
    rt, prs, calls, _, ref = pm_ok
    give(rt, "pm", pr=ref, sha=HEAD)
    store.update_meta(name, {"uid": "replaced"})
    if name == "pm":
        store.update_meta("c1", {"parent_uid": "replaced"})
    cycle(rt)
    assert calls == []


def test_an_ok_does_not_follow_the_child_to_another_pm(pm_ok):
    rt, prs, calls, _, ref = pm_ok
    give(rt, "pm", pr=ref, sha=HEAD)
    store.update_meta("c10", {"merge_policy": "merge-on-pm-ok"})
    (Path(store.session_dir("c1")) / "meta.json").write_text(
        json.dumps({**store.read_meta("c1"), "parent": "c10", "parent_uid": ""}))
    cycle(rt)
    assert calls == []


def test_a_head_with_no_checks_merges_only_once_the_ok_is_old_enough(pm_ok, monkeypatch):
    rt, prs, calls, _, ref = pm_ok
    prs[0]["commits"]["nodes"][0]["commit"]["statusCheckRollup"] = None  # just pushed, or a repository without CI
    give(rt, "pm", pr=ref, sha=HEAD)
    cycle(rt)
    assert calls == []
    later = pr_watcher.time.time() + pr_watcher.NO_CHECKS_GRACE
    monkeypatch.setattr(pr_watcher.time, "time", lambda: later)
    cycle(rt)
    assert [c[-1] for c in calls] == [HEAD]


def test_a_retargeted_pr_needs_a_new_ok(pm_ok):
    rt, prs, calls, _, ref = pm_ok
    prs[0]["baseRefName"] = "feat/below"
    give(rt, "pm", pr=ref, sha=HEAD)
    prs[0]["baseRefName"] = "main"
    cycle(rt)
    assert calls == []
    give(rt, "pm", pr=ref, sha=HEAD)
    cycle(rt)
    assert len(calls) == 1


def test_github_auto_merge_already_on_is_told_to_the_pm_once_and_with_the_ok(pm_ok):
    rt, prs, calls, _, ref = pm_ok
    prs[0]["autoMergeRequest"] = {"enabledAt": "2026-01-01T00:00:00Z"}
    cycle(rt)
    cycle(rt)
    assert [result for result, _ in merge_events("pm")] == ["auto_merge_on"]
    assert "--disable-auto" in give(rt, "pm", pr=ref, sha=HEAD)["warning"]


@pytest.mark.parametrize("damage", [
    "{not json", "[]", "null", '{"%(key)s": "yes"}', '{"%(key)s": {"sha": "%(sha)s"}}'])
def test_a_damaged_approvals_file_is_no_ok(pm_ok, damage):
    rt, prs, calls, _, ref = pm_ok
    give(rt, "pm", pr=ref, sha=HEAD)
    (Path(store.state_dir()) / "pr-approvals.json").write_text(damage % {"key": ref.lower(), "sha": HEAD})
    cycle(rt)
    assert calls == []


def test_a_merge_ready_pr_that_is_retargeted_asks_the_pm_again_once(pm_ok):
    rt, prs, calls, _, ref = pm_ok

    def asked():
        return [e for e in events.read("pm", "pr") if e["to"] == "merge_ready" and not e["ok"]]

    cycle(rt)
    before = len(asked())
    assert give(rt, "pm", pr=ref, sha=HEAD)["base"] == "main"
    prs[0]["baseRefName"] = "release"
    cycle(rt)
    cycle(rt)
    assert calls == [] and len(asked()) == before + 1
    assert (asked()[-1]["from"], asked()[-1]["sha"]) == ("merge_ready", HEAD)
