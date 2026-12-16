import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import release
import runtime
import server
import updates

UPDATE_ENV = ("DEVBOX_UPDATES_MODE", "DEVBOX_UPDATES_CHANNEL", "DEVBOX_UPDATES_CHECK_EVERY", "DEVBOX_UPDATES_WINDOW",
              "DEVBOX_NATIVE", "KUBERNETES_SERVICE_HOST", "DEVBOX_CONFIG")


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    for name in UPDATE_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("DEVBOX_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(release, "version", lambda: "0.3.0")
    (tmp_path / ".config/devbox").mkdir(parents=True)
    return tmp_path


def gh_release(tag, prerelease=False, draft=False, signed=True, body="notes"):
    assets = [{"name": n} for n in ("SHA256SUMS", "SHA256SUMS.minisig")] if signed else []
    return {"tag_name": tag, "prerelease": prerelease, "draft": draft, "body": body, "assets": assets,
            "html_url": "https://github.com/cvillarr23/devbox/releases/tag/" + tag, "published_at": "2026-12-16T00:00:00Z"}


class FakeGitHub:
    """Answers like api.github.com and records the requests."""

    def __init__(self, status=200, body=None, etag='"e1"'):
        self.status, self.body, self.etag, self.calls = status, body, etag, []

    async def __call__(self, url, headers):
        self.calls.append((url, dict(headers)))
        return self.status, self.etag, self.body


@pytest.mark.parametrize("a,b", [("0.3.1", "0.3.0"), ("0.10.0", "0.9.9"), ("1.0.0", "1.0.0-rc.2"),
                                 ("1.0.0-rc.10", "1.0.0-rc.2"), ("1.0.0-rc.1", "1.0.0-beta"),
                                 ("v0.3.1", "0.3.0"), ("1.0.0-rc.1.1", "1.0.0-rc.1")])
def test_newer_orders_releases_and_pre_releases(a, b):
    assert updates.newer(a, b) and not updates.newer(b, a)


@pytest.mark.parametrize("a,b", [("0.3.0", "0.3.0"), ("0.3.1", "unknown"), ("main", "0.3.0"), ("0.3", "0.2.0")])
def test_newer_is_false_for_equal_or_unparseable_versions(a, b):
    assert not updates.newer(a, b)


def test_channels_skip_drafts_and_offer_pre_releases_only_when_chosen():
    releases = [gh_release("v0.4.0", draft=True), gh_release("v0.3.2-rc.1", prerelease=True), gh_release("v0.3.1"),
                gh_release("not-a-version")]
    assert updates.pick_release(releases, "stable")["tag_name"] == "v0.3.1"
    assert updates.pick_release(releases, "pre-release")["tag_name"] == "v0.3.2-rc.1"
    assert updates.pick_release([gh_release("v1.0.0", draft=True)], "stable") is None


@pytest.mark.parametrize("env,kind", [({"DEVBOX_NATIVE": "1"}, "native"), ({"KUBERNETES_SERVICE_HOST": "10.0.0.1"},
                                      "kubernetes"), ({}, "docker")])
def test_install_kind(env, kind):
    assert updates.install_kind(env) == kind


@pytest.mark.asyncio
async def test_check_keeps_the_release_and_sends_its_etag_next_time():
    github = FakeGitHub(body=gh_release("v0.3.1", body="## Fixes\n- one"))
    state = await updates.check({}, "stable", now=100, get=github)
    assert github.calls[0][0] == updates.API + "/releases/latest"
    assert "If-None-Match" not in github.calls[0][1] and github.calls[0][1]["User-Agent"] == "devbox/0.3.0"
    assert state["latest"] == {"version": "0.3.1", "notes": "## Fixes\n- one", "prerelease": False, "verified": True,
                               "url": "https://github.com/cvillarr23/devbox/releases/tag/v0.3.1",
                               "published_at": "2026-12-16T00:00:00Z"}
    unchanged = FakeGitHub(status=304, body=None)
    again = await updates.check(state, "stable", now=200, get=unchanged)
    assert unchanged.calls[0][1]["If-None-Match"] == '"e1"'
    assert again["latest"] == state["latest"] and again["checked_at"] == 200


@pytest.mark.asyncio
async def test_a_failed_check_keeps_the_last_answer_and_says_why():
    state = {"url": updates.releases_url("stable"), "latest": {"version": "0.3.1"}, "checked_at": 1}
    failed = await updates.check(state, "stable", now=5, get=FakeGitHub(status=403))
    assert failed["latest"] == {"version": "0.3.1"} and failed["error"] == "GitHub answered 403"

    async def offline(url, headers):
        raise updates.aiohttp.ClientConnectionError()
    failed = await updates.check(state, "stable", now=5, get=offline)
    assert failed["error"] == "cannot reach GitHub (ClientConnectionError)"


@pytest.mark.asyncio
async def test_the_pre_release_channel_asks_for_the_list_and_drops_a_stale_etag():
    state = {"url": updates.releases_url("stable"), "etag": '"old"'}
    github = FakeGitHub(body=[gh_release("v0.3.1"), gh_release("v0.4.0-rc.1", prerelease=True)])
    new = await updates.check(state, "pre-release", now=1, get=github)
    assert github.calls[0][0].endswith("/releases?per_page=20") and "If-None-Match" not in github.calls[0][1]
    assert new["latest"]["version"] == "0.4.0-rc.1"


def test_due_after_the_interval_or_a_channel_change(home):
    state = {"url": updates.releases_url("stable"), "checked_at": 1000}
    assert not updates.due(state, "stable", 1000 + 6 * 3600 - 1)
    assert updates.due(state, "stable", 1000 + 6 * 3600)
    assert updates.due(state, "pre-release", 1001)


def test_available_only_offers_a_newer_release_on_the_chosen_channel():
    assert updates.available({"latest": {"version": "0.3.1"}}, "stable")["version"] == "0.3.1"
    assert updates.available({"latest": {"version": "0.3.0"}}, "stable") is None
    pre = {"latest": {"version": "0.4.0-rc.1", "prerelease": True}}
    assert updates.available(pre, "stable") is None and updates.available(pre, "pre-release")
    assert updates.available({}, "stable") is None


def test_instructions_per_install():
    assert updates.instructions("native", "0.3.1")["commands"] == ["scripts/install-macos.sh --version 0.3.1"]
    kube = updates.instructions("kubernetes", "0.3.1")
    assert "Argo CD" in kube["text"] and kube["commands"] == []
    docker = updates.instructions("docker", "0.3.1")
    assert docker["commands"] == ["docker compose pull && docker compose up -d"]
    assert any("/v0.3.1/compose.work.yaml" in c for c in docker["work_profile"])
    assert not any("Lo .env " in c for c in docker["work_profile"])  # never overwrites the user's .env


def test_helpers_report_each_environments_release():
    rt = SimpleNamespace(remotes={"a": SimpleNamespace(version="0.2.10"), "b": SimpleNamespace(version=None)},
                         sessions={"a": {"environment": "mac"}, "b": {"environment": "nas"}})
    assert updates.helpers(rt) == {"mac": "0.2.10"}


@pytest.mark.asyncio
async def test_refresh_checks_only_when_due_and_saves_the_answer(home, monkeypatch):
    github = FakeGitHub(body=gh_release("v0.3.1"))
    monkeypatch.setattr(updates, "fetch", github)
    await updates.refresh()
    await updates.refresh()
    assert len(github.calls) == 1
    assert updates.load_state()["latest"]["version"] == "0.3.1"
    await updates.refresh(force=True)  # within REFRESH_GAP of the last check
    assert len(github.calls) == 1


@pytest.mark.asyncio
async def test_off_never_asks_github(home, monkeypatch):
    monkeypatch.setenv("DEVBOX_UPDATES_MODE", "off")
    github = FakeGitHub(body=gh_release("v0.3.1"))
    monkeypatch.setattr(updates, "fetch", github)
    await updates.cycle(SimpleNamespace())
    assert github.calls == []


@pytest_asyncio.fixture
async def dashboard(tmp_path, monkeypatch):
    monkeypatch.setenv("DEVBOX_ENVIRONMENTS", str(tmp_path / "environments.yaml"))
    monkeypatch.setenv("DEVBOX_SOCKET", str(tmp_path / "control.sock"))
    app = server.create_app(runtime.Runtime())
    async with TestClient(TestServer(app), headers={"Authorization": "Bearer " + app["token"]}) as client:
        yield client


@pytest.mark.asyncio
async def test_api_and_doctor_show_the_offered_release(dashboard, home):
    updates.save_state({"url": updates.releases_url("stable"), "checked_at": 5,
                        "latest": {"version": "0.3.1", "notes": "n", "verified": True, "prerelease": False}})
    body = await (await dashboard.get("/api/updates")).json()
    assert body["current"] == "0.3.0" and body["available"] and body["kind"] == "docker"
    assert body["mode"] == "notify" and body["instructions"]["commands"]
    doctor = (await (await dashboard.get("/api/doctor")).json())["update"]
    assert doctor["latest"] == "0.3.1" and doctor["available"] and "notes" not in doctor
