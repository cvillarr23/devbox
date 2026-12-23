"""Jira work items: keys from branches, PR titles and spawn --issue; titles and states from a cached
read-only lookup that only the watcher's cycle refreshes. The HTTP call is mocked."""
import asyncio
import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.ci import pr_watcher
from devbox.runtime import spawn
from devbox.store import work_items

JIRA = work_items.PROVIDERS["jira"]
GITHUB_PR = {"ref": "acme/billing#44", "title": "ACME-9 totals",
             "issue": {"ref": "acme/billing#12", "url": "https://github.com/acme/billing/issues/12", "title": "Fix totals", "state": "OPEN"}}


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def http_error(code):
    return urllib.error.HTTPError("https://example.atlassian.net/x", code, "err", {}, io.BytesIO(b""))


@pytest.fixture
def jira(tmp_path, monkeypatch):
    """Jira configured in a scratch user config, with a fresh cache and a recorded urlopen."""
    config = tmp_path / "config.toml"
    config.write_text('[jira]\nbase_url = "https://example.atlassian.net/"\nemail = "me@example.com"\n')
    (tmp_path / "jira-token").write_text("s3cret-token\n")
    monkeypatch.setenv("DEVBOX_CONFIG", str(config))
    monkeypatch.delenv("DEVBOX_JIRA_TOKEN_FILE", raising=False)
    monkeypatch.setattr(JIRA, "cache", {})
    monkeypatch.setattr(JIRA, "wanted", {})
    monkeypatch.setattr(JIRA, "_warned", set())
    calls, replies = [], {}

    def urlopen(request, timeout):
        calls.append(request)
        reply = replies.get(request.full_url.split("/issue/")[1].split("?")[0], {"fields": {"summary": "S", "status": {"name": "To Do"}}})
        if isinstance(reply, Exception):
            raise reply
        return Response(json.dumps(reply).encode())

    monkeypatch.setattr(work_items.urllib.request, "urlopen", urlopen)
    return {"config": config, "calls": calls, "replies": replies, "dir": tmp_path}


@pytest.fixture
def no_jira(tmp_path, monkeypatch):
    monkeypatch.setenv("DEVBOX_CONFIG", str(tmp_path / "missing.toml"))
    monkeypatch.setattr(JIRA, "cache", {})
    monkeypatch.setattr(JIRA, "wanted", {})


def test_branch_keys(jira):
    for branch in ("feat/ACME-123-foo", "ACME-123-foo", "ACME-123", "user/fix/ACME-123_x"):
        found = work_items.resolve({}, None, branch)
        assert (found["provider"], found["key"], found["url"]) == ("jira", "ACME-123", "https://example.atlassian.net/browse/ACME-123"), branch
    for branch in ("main", "feat/acme-123-lower", "XACME-12a", "feat/A-1"):
        assert work_items.resolve({}, None, branch) is None, branch


def test_github_wins_where_it_matched_before(jira):
    assert work_items.resolve({}, None, "feat/12-ACME-5")["key"] == "#12"   # a GitHub number in the branch
    assert work_items.resolve({}, GITHUB_PR, "ACME-5")["key"] == "acme/billing#12"  # the PR's closing reference


def test_pr_title_beats_the_branch(jira):
    pr = {"ref": "acme/billing#44", "title": "ACME-9: add totals", "issue": None}
    assert work_items.resolve({}, pr, "feat/12-x")["key"] == "ACME-9"
    assert work_items.resolve({}, {"title": "no key"}, "ACME-5-x")["key"] == "ACME-5"


def test_off_without_base_url_so_github_only_setups_do_not_change(no_jira):
    assert work_items.resolve({}, None, "UTF-8-fix") is None
    assert work_items.resolve({}, {"title": "ACME-9 x"}, "feat/ACME-1") is None
    assert work_items.resolve({}, None, "feat/186-work-items")["key"] == "#186"
    work_items.PROVIDERS["jira"].refresh_now()  # nothing wanted, nothing configured: no call, no error


def test_spawn_issue_jira_key(jira):
    found = spawn.plan({"issue": "acme-123"})["issue"]
    assert found == work_items.item("jira", "ACME-123", url="https://example.atlassian.net/browse/ACME-123")
    assert spawn.plan({"issue": "12"})["issue"]["key"] == "#12"
    assert spawn.plan({"issue": "acme/billing#12"})["issue"]["url"] == "https://github.com/acme/billing/issues/12"
    with pytest.raises(ValueError):
        spawn.plan({"issue": "not an issue"})


def test_spawn_issue_without_config_stores_the_key_and_fills_the_url_later(no_jira, tmp_path, monkeypatch):
    stored = spawn.plan({"issue": "ACME-123"})["issue"]
    assert stored == work_items.item("jira", "ACME-123")
    assert work_items.validate(stored) is None
    config = tmp_path / "config.toml"
    config.write_text('[jira]\nbase_url = "https://example.atlassian.net"\n')
    monkeypatch.setenv("DEVBOX_CONFIG", str(config))
    assert work_items.resolve(stored, None, "")["url"] == "https://example.atlassian.net/browse/ACME-123"


def test_resolve_never_calls_out_and_refresh_fills_title_and_state(jira):
    jira["replies"]["ACME-123"] = {"fields": {"summary": "Partner webhook", "status": {"name": "In Progress"}}}
    first = work_items.resolve({}, None, "feat/ACME-123-x")
    assert (first["title"], first["state"]) == ("", "") and jira["calls"] == []
    asyncio.run(work_items.refresh())
    [request] = jira["calls"]
    assert request.full_url == "https://example.atlassian.net/rest/api/3/issue/ACME-123?fields=summary,status,issuelinks,parent"
    assert request.get_header("Authorization") == "Basic bWVAZXhhbXBsZS5jb206czNjcmV0LXRva2Vu"  # me@example.com:s3cret-token
    found = work_items.resolve({}, None, "feat/ACME-123-x")
    assert (found["title"], found["state"]) == ("Partner webhook", "in progress")
    asyncio.run(work_items.refresh())
    assert len(jira["calls"]) == 1  # still fresh: no second lookup


def test_stored_item_is_filled_from_the_cache(jira):
    JIRA.cache["ACME-7"] = {"title": "Seven", "state": "done", "at": 9e18}
    found = work_items.resolve(work_items.item("jira", "ACME-7"), None, "")
    assert (found["title"], found["state"], found["url"]) == ("Seven", "done", "https://example.atlassian.net/browse/ACME-7")
    other = work_items.resolve(work_items.item("jira", "ACME-8"), {"title": "ACME-7 x"}, "")
    assert other["key"] == "ACME-8"  # a stored item is not replaced by a different key in the PR title


def test_api_url_and_token_file_override(jira, monkeypatch):
    jira["config"].write_text('[jira]\nbase_url = "https://example.atlassian.net"\nemail = "me@example.com"\n'
                              'api_url = "https://api.atlassian.com/ex/jira/abc-123"\n')
    other = jira["dir"] / "other-token"
    other.write_text("t2")
    monkeypatch.setenv("DEVBOX_JIRA_TOKEN_FILE", str(other))
    work_items.resolve({}, None, "ACME-1")
    asyncio.run(work_items.refresh())
    [request] = jira["calls"]
    assert request.full_url.startswith("https://api.atlassian.com/ex/jira/abc-123/rest/api/3/issue/ACME-1?")
    assert request.get_header("Authorization") == "Basic bWVAZXhhbXBsZS5jb206dDI="  # me@example.com:t2
    assert work_items.resolve({}, None, "ACME-1")["url"] == "https://example.atlassian.net/browse/ACME-1"


def test_missing_token_logs_once_and_never_calls(jira, capsys):
    (jira["dir"] / "jira-token").unlink()
    work_items.resolve({}, None, "ACME-1")
    asyncio.run(work_items.refresh())
    asyncio.run(work_items.refresh())
    assert jira["calls"] == []
    assert capsys.readouterr().err.count("jira:") == 1


def test_plain_http_api_never_sends_the_token(jira, capsys):
    jira["config"].write_text('[jira]\nbase_url = "http://jira.example.com/"\nemail = "me@example.com"\n')
    work_items.resolve({}, None, "ACME-1")
    asyncio.run(work_items.refresh())
    assert jira["calls"] == []
    assert "must be https://" in capsys.readouterr().err


def test_401_logs_once_without_the_token_and_404_caches_empty(jira, capsys):
    jira["replies"]["ACME-1"] = http_error(401)
    work_items.resolve({}, None, "ACME-1")
    asyncio.run(work_items.refresh())
    asyncio.run(work_items.refresh())
    err = capsys.readouterr().err
    assert err.count("HTTP 401") == 1 and "s3cret" not in err
    assert "ACME-1" not in JIRA.cache  # retried next cycle, still quietly
    jira["replies"]["ACME-2"] = http_error(404)
    work_items.resolve({}, None, "ACME-2")
    JIRA.wanted.pop("ACME-1")
    asyncio.run(work_items.refresh())
    assert JIRA.cache["ACME-2"]["title"] == "" and work_items.resolve({}, None, "ACME-2")["key"] == "ACME-2"
    assert "s3cret" not in capsys.readouterr().err


def test_network_error_is_quiet(jira, capsys):
    jira["replies"]["ACME-1"] = urllib.error.URLError("down")
    work_items.resolve({}, None, "ACME-1")
    asyncio.run(work_items.refresh())
    asyncio.run(work_items.refresh())
    assert capsys.readouterr().err.count("jira:") == 1


def test_unseen_keys_are_forgotten(jira, monkeypatch):
    JIRA.wanted["ACME-OLD"] = 0
    asyncio.run(work_items.refresh())
    assert "ACME-OLD" not in JIRA.wanted and jira["calls"] == []


def test_watcher_cycle_refreshes_even_when_gh_fails(jira, monkeypatch):
    async def failing(*args, **kwargs):
        raise RuntimeError("no gh")

    monkeypatch.setattr(pr_watcher.environments, "run", failing)
    work_items.resolve({}, None, "ACME-1")
    asyncio.run(pr_watcher.cycle(object()))
    assert len(jira["calls"]) == 1


def test_pr_summary_carries_the_title():
    pr = {"number": 5, "title": "ACME-9 totals", "url": "u", "merged": False, "state": "OPEN",
          "repository": {"nameWithOwner": "o/r"}, "commits": {"nodes": []}}
    assert pr_watcher.summary(pr)["title"] == "ACME-9 totals"


def test_issue_links_come_in_the_same_lookup_and_read_by_direction(jira):
    jira["replies"]["ACME-123"] = {"fields": {"summary": "S", "status": {"name": "To Do"}, "issuelinks": [
        {"type": {"name": "Blocks"}, "outwardIssue": {"key": "ACME-200"}},
        {"type": {"name": "Blocks"}, "inwardIssue": {"key": "ACME-7"}},
        {"type": {"name": "Relates"}, "outwardIssue": {"key": "ACME-9"}},
        {"type": {"name": "Blocks"}, "outwardIssue": {"key": "not a key"}},
        "junk"]}}
    assert "links" not in work_items.resolve({}, None, "feat/ACME-123-x")
    asyncio.run(work_items.refresh())
    assert len(jira["calls"]) == 1
    assert work_items.resolve({}, None, "feat/ACME-123-x")["links"] == [
        {"type": "blocks", "key": "ACME-200"}, {"type": "blocked_by", "key": "ACME-7"}, {"type": "relates", "key": "ACME-9"}]


def test_github_issue_links_ride_on_the_pr_closing_issue():
    pr = {**GITHUB_PR, "issue": {**GITHUB_PR["issue"], "links": [{"type": "blocked_by", "key": "acme/billing#3"}]}}
    assert work_items.resolve({}, pr, "")["links"] == [{"type": "blocked_by", "key": "acme/billing#3"}]
    stored = {"provider": "github", "key": "acme/billing#12"}
    assert work_items.resolve(stored, pr, "")["links"] == [{"type": "blocked_by", "key": "acme/billing#3"}]
    assert "links" not in work_items.resolve({}, GITHUB_PR, "")


def test_refresh_fills_the_parent_epic_from_the_same_lookup(jira):
    jira["replies"]["ACME-5"] = {"fields": {"summary": "Child", "status": {"name": "To Do"},
                                            "parent": {"key": "ACME-1", "fields": {"summary": "Billing epic"}}}}
    work_items.resolve({}, None, "ACME-5")
    asyncio.run(work_items.refresh())
    assert len(jira["calls"]) == 1
    assert work_items.resolve({}, None, "ACME-5")["parent"] == {
        "provider": "jira", "key": "ACME-1", "title": "Billing epic", "url": "https://example.atlassian.net/browse/ACME-1"}


def test_epic_link_field_is_the_parent_when_jira_has_no_parent(jira):
    jira["config"].write_text('[jira]\nbase_url = "https://example.atlassian.net"\nemail = "me@example.com"\n'
                              'epic_link_field = "customfield_10014"\n')
    jira["replies"]["ACME-5"] = {"fields": {"summary": "Child", "status": {"name": "To Do"}, "customfield_10014": "ACME-2"}}
    work_items.resolve({}, None, "ACME-5")
    asyncio.run(work_items.refresh())
    [request] = jira["calls"]
    assert request.full_url.endswith("?fields=summary,status,issuelinks,parent,customfield_10014")
    parent = work_items.resolve({}, None, "ACME-5")["parent"]
    assert (parent["key"], parent["title"]) == ("ACME-2", "")


def test_a_bad_epic_link_field_is_ignored(jira):
    jira["config"].write_text('[jira]\nbase_url = "https://example.atlassian.net"\nemail = "me@example.com"\n'
                              'epic_link_field = "summary&x=1"\n')
    work_items.resolve({}, None, "ACME-5")
    asyncio.run(work_items.refresh())
    [request] = jira["calls"]
    assert request.full_url.endswith("?fields=summary,status,issuelinks,parent")
    assert "parent" not in work_items.resolve({}, None, "ACME-5")
