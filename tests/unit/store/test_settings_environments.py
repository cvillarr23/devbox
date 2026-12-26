import sys
from pathlib import Path

import aiohttp
import pytest
import pytest_asyncio
import yaml
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))

from devbox.store import environments
from devbox.runtime import runtime
from devbox.gateway import server


@pytest.fixture
def files(tmp_path, monkeypatch):
    monkeypatch.setenv("DEVBOX_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DEVBOX_ENVIRONMENTS", str(tmp_path / "environments.yaml"))
    monkeypatch.delenv("DEVBOX_DEFAULT_ENVIRONMENT", raising=False)
    base = tmp_path / "environments.yaml"
    base.write_text("# my hosts\nenvironments:\n  box:\n    type: ssh\n    host: box  # alias\n")
    return base, tmp_path / "state/environments.local.yaml"


@pytest_asyncio.fixture
async def dashboard(files, tmp_path, monkeypatch):
    monkeypatch.setenv("DEVBOX_SOCKET", str(tmp_path / "control.sock"))
    app = server.create_app(runtime.Runtime())
    async with TestClient(TestServer(app), headers={"Authorization": "Bearer " + app["token"]}) as client:
        client.origin = str(client.make_url("")).rstrip("/")
        yield client, app


def by_name(listing):
    return {e["name"]: e for e in listing}


def test_the_dashboards_file_adds_and_replaces_entries_of_the_environments_file(files):
    base, local = files
    environments.save("box", {"type": "ssh", "host": "other", "auto_bootstrap": True})
    environments.save("pod", {"type": "kubernetes", "namespace": "n", "selector": "app=x", "container": "c", "context": ""})
    targets = environments.load()
    assert targets["box"] == {"type": "ssh", "host": "other", "auto_bootstrap": True}
    assert "context" not in targets["pod"]
    listing = by_name(environments.describe(targets, "local"))
    assert [listing[n]["source"] for n in ("local", "box", "pod")] == ["built in", "dashboard", "dashboard"]
    assert listing["box"]["shadows"] and not listing["pod"]["shadows"]
    assert "# my hosts" in base.read_text()  # the environments file is never written
    assert local.stat().st_mode & 0o777 == 0o600
    environments.remove("box")
    assert environments.load()["box"]["host"] == "box"
    assert environments.describe(environments.load(), "local")[1]["source"] == "environments file"


@pytest.mark.parametrize("name,config,match", [
    ("local", {"type": "ssh", "host": "h"}, "built in"),
    ("bad name", {"type": "ssh", "host": "h"}, "invalid environment name"),
    ("x", {"type": "local"}, "Only ssh and kubernetes"),
    ("x", {"type": "ssh", "host": "-oProxyCommand=evil"}, "invalid host"),
    ("x", {"type": "ssh", "host": "h", "path": ["relative"]}, "path"),
    ("x", {"type": "ssh", "host": "h", "auto_bootstrap": "yes"}, "auto_bootstrap"),
    ("x", {"type": "kubernetes", "namespace": "n"}, "selector"),
    ("x", {"type": "ssh", "host": "h", "default_provider": "Not An Id"}, "default_provider"),
    ("local", {"type": "local", "default_provider": "../x"}, "default_provider"),
])
def test_save_refuses_what_load_would_refuse(files, name, config, match):
    with pytest.raises(ValueError, match=match):
        environments.save(name, config)
    assert not files[1].exists()


def test_save_keeps_only_the_keys_devbox_reads(files):
    environments.save("x", {"type": "ssh", "host": "h", "command": "rm -rf /", "path": ["/opt/bin"]})
    assert yaml.safe_load(files[1].read_text())["environments"]["x"] == {"type": "ssh", "host": "h", "path": ["/opt/bin"]}


def test_default_provider_round_trips_and_the_local_environment_takes_only_that(files):
    environments.save("x", {"type": "ssh", "host": "h", "default_provider": "opencode-go"})
    environments.save("local", {"type": "local", "default_provider": "ollama", "path": ["/opt/bin"]})
    targets = environments.load()
    assert targets["x"]["default_provider"] == "opencode-go"
    assert targets["local"] == {"type": "local", "default_provider": "ollama"}
    environments.save("local", {"type": "local", "default_provider": ""})
    assert "local" not in yaml.safe_load(files[1].read_text())["environments"]
    assert environments.load()["local"] == {"type": "local"}


def test_only_dashboard_entries_can_be_removed(files):
    with pytest.raises(ValueError, match="not an environment added in the dashboard"):
        environments.remove("box")


@pytest.mark.asyncio
async def test_api_adds_edits_and_removes_live(dashboard):
    client, app = dashboard
    headers = {"Origin": client.origin}
    r = await client.put("/api/environments/mac", json={"type": "ssh", "host": "mac"}, headers=headers)
    assert r.status == 200 and by_name(await r.json())["mac"]["source"] == "dashboard"
    assert app["runtime"].targets["mac"]["host"] == "mac"  # new sessions can use it at once
    r = await client.put("/api/environments/mac", json={"type": "ssh", "host": "-x"}, headers=headers)
    assert r.status == 400 and "invalid host" in (await r.json())["error"]
    app["runtime"].sessions["s1"] = {"environment": "mac", "connection": "disconnected"}
    r = await client.delete("/api/environments/mac", headers=headers)
    assert r.status == 400 and "s1" in (await r.json())["error"]
    del app["runtime"].sessions["s1"]
    assert (await client.delete("/api/environments/mac", headers=headers)).status == 200
    assert "mac" not in app["runtime"].targets
    assert (await client.delete("/api/environments/box", headers=headers)).status == 400


@pytest.mark.asyncio
async def test_a_dashboard_copy_of_a_file_entry_can_go_even_with_sessions(dashboard):
    client, app = dashboard
    headers = {"Origin": client.origin}
    await client.put("/api/environments/box", json={"type": "ssh", "host": "new"}, headers=headers)
    app["runtime"].sessions["s1"] = {"environment": "box", "connection": "disconnected"}
    assert (await client.delete("/api/environments/box", headers=headers)).status == 200
    assert app["runtime"].targets["box"]["host"] == "box"


@pytest.mark.asyncio
async def test_the_default_environment_cannot_be_removed(dashboard, monkeypatch):
    client, app = dashboard
    headers = {"Origin": client.origin}
    await client.put("/api/environments/mac", json={"type": "ssh", "host": "mac"}, headers=headers)
    app["runtime"].default_environment = "mac"
    r = await client.delete("/api/environments/mac", headers=headers)
    assert r.status == 400 and "default environment" in (await r.json())["error"]
    app["runtime"].default_environment = "local"
    monkeypatch.setenv("DEVBOX_DEFAULT_ENVIRONMENT", "mac")  # the default after the next restart
    assert (await client.delete("/api/environments/mac", headers=headers)).status == 400


@pytest.mark.asyncio
async def test_agents_and_access_only_cannot_edit(dashboard, files):
    client, app = dashboard
    assert (await client.put("/api/environments/mac", json={"type": "ssh", "host": "mac"})).status == 403
    site = web.UnixSite(client.server.runner, app["socket"])
    await site.start()
    try:
        async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=app["socket"])) as unix:
            async with unix.get("http://devbox/api/environments") as r:
                assert r.status == 200
            async with unix.put("http://devbox/api/environments/mac", json={"type": "ssh", "host": "mac"},
                                headers={"Origin": "http://devbox"}) as r:
                assert r.status == 403
            async with unix.post("http://devbox/api/environments/box/test", json={}) as r:
                assert r.status == 403
    finally:
        await site.stop()
    app["user_actions"] = "access-only"
    r = await client.put("/api/environments/mac", json={"type": "ssh", "host": "mac"}, headers={"Origin": client.origin})
    assert r.status == 403
    assert not files[1].exists()


@pytest.mark.asyncio
async def test_test_reports_each_step_and_whether_bootstrap_is_needed(dashboard, monkeypatch):
    client, app = dashboard
    headers = {"Origin": client.origin}
    calls = []

    async def run(argv, data=None, timeout=20):
        calls.append(argv)
        if "command -v zellij" in argv[-1]:
            return b"present\n"
        return b"3.12.1\n"

    async def no_helper(self):
        raise RuntimeError("Target control connection closed")

    monkeypatch.setattr(environments, "run", run)
    monkeypatch.setattr(runtime.Remote, "_open", no_helper)
    body = await (await client.post("/api/environments/box/test", json={}, headers=headers)).json()
    assert body["ok"] is False and body["needs_bootstrap"] is True
    assert [s["ok"] for s in body["steps"]] == [True, False]
    assert body["steps"][0]["detail"] == "python3 3.12.1" and calls[0][0] == "ssh"

    async def no_zellij(argv, data=None, timeout=20):
        if "command -v zellij" in argv[-1]:
            return b"missing\n"
        return b"3.12.1\n"

    monkeypatch.setattr(environments, "run", no_zellij)
    body = await (await client.post("/api/environments/box/test", json={}, headers=headers)).json()
    assert body["ok"] is False and body["needs_bootstrap"] is False
    assert "zellij" in body["steps"][1]["detail"]
    monkeypatch.setattr(environments, "run", run)

    async def same_helper(self):
        return {"version": runtime.release.version(), "bundle": runtime.bootstrap.bundle_hash()}

    monkeypatch.setattr(runtime.Remote, "_open", same_helper)
    body = await (await client.post("/api/environments/box/test", json={}, headers=headers)).json()
    assert body["ok"] is True and body["needs_bootstrap"] is False

    async def unreachable(argv, data=None, timeout=20):
        raise RuntimeError("ssh: Could not resolve hostname box")

    monkeypatch.setattr(environments, "run", unreachable)
    body = await (await client.post("/api/environments/box/test", json={}, headers=headers)).json()
    assert body == {"ok": False, "needs_bootstrap": False,
                    "steps": [{"step": "Reach", "ok": False, "detail": "ssh: Could not resolve hostname box"}]}
    assert (await client.post("/api/environments/nope/test", json={}, headers=headers)).status == 400


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [RuntimeError("connection reset"), OSError("ssh unavailable"),
                                     ValueError("invalid transport"), runtime.asyncio.TimeoutError()])
async def test_zellij_probe_failure_is_not_reported_as_missing(dashboard, monkeypatch, failure):
    client, _ = dashboard

    async def run(argv, data=None, timeout=20):
        if "command -v zellij" in argv[-1]:
            raise failure
        return b"3.12.1\n"

    async def no_helper(self):
        raise RuntimeError("Target control connection closed")

    monkeypatch.setattr(environments, "run", run)
    monkeypatch.setattr(runtime.Remote, "_open", no_helper)
    body = await (await client.post("/api/environments/box/test", json={},
                                   headers={"Origin": client.origin})).json()
    assert body["ok"] is False and body["needs_bootstrap"] is False
    assert [s["ok"] for s in body["steps"]] == [True, False]
    assert "Could not check zellij" in body["steps"][1]["detail"]
    assert "lacks a prerequisite" not in body["steps"][1]["detail"]


@pytest.mark.asyncio
async def test_zellij_probe_uses_target_path_and_requires_an_explicit_result(tmp_path, monkeypatch):
    base = tmp_path / "base"
    base.mkdir()
    (base / "sh").symlink_to("/bin/sh")
    extra = tmp_path / "extra"
    extra.mkdir()
    zellij = extra / "zellij"
    zellij.write_text("#!/bin/sh\n")
    zellij.chmod(0o755)
    monkeypatch.setenv("PATH", str(base))

    assert await runtime._zellij_missing({"type": "local"}) is True
    assert await runtime._zellij_missing({"type": "local", "path": [str(extra)]}) is False

    async def unexpected(argv, data=None, timeout=20):
        return b"unexpected\n"

    monkeypatch.setattr(environments, "run", unexpected)
    with pytest.raises(ValueError, match="Unexpected zellij check result"):
        await runtime._zellij_missing({"type": "local"})


@pytest.mark.asyncio
async def test_doctor_asks_the_targets_helper(dashboard, monkeypatch):
    client, _ = dashboard
    asked = []

    async def connect(self):
        self.features = frozenset()

    async def call(self, data, timeout=15):
        asked.append(data)
        return {"python": "3.12"}

    async def close(self):
        pass

    async def resolve(config):
        return dict(config)

    monkeypatch.setattr(environments, "resolve", resolve)
    monkeypatch.setattr(runtime.Remote, "connect", connect)
    monkeypatch.setattr(runtime.Remote, "call", call)
    monkeypatch.setattr(runtime.Remote, "close", close)
    r = await client.get("/api/environments/box/doctor")
    assert r.status == 200 and await r.json() == {"python": "3.12"} and asked == [{"operation": "doctor"}]

    async def offline(self):
        raise RuntimeError("ssh: connection refused")

    monkeypatch.setattr(runtime.Remote, "connect", offline)
    r = await client.get("/api/environments/box/doctor")
    assert r.status == 502 and "connection refused" in (await r.json())["error"]


@pytest.mark.asyncio
async def test_a_missing_prerequisite_is_not_a_bootstrap_fix(dashboard, monkeypatch):
    client, app = dashboard
    headers = {"Origin": client.origin}

    async def run(argv, data=None, timeout=20):
        return b"3.8.10\n"

    monkeypatch.setattr(environments, "run", run)
    body = await (await client.post("/api/environments/box/test", json={}, headers=headers)).json()
    assert body["ok"] is False and body["needs_bootstrap"] is False
    assert "needs 3.10" in body["steps"][0]["detail"] and len(body["steps"]) == 1

    async def run_new(argv, data=None, timeout=20):
        return b"3.12.1\n"

    async def no_zellij(self):
        raise ValueError("Missing dependencies: zellij")

    monkeypatch.setattr(environments, "run", run_new)
    monkeypatch.setattr(runtime.Remote, "_open", no_zellij)
    body = await (await client.post("/api/environments/box/test", json={}, headers=headers)).json()
    assert body["ok"] is False and body["needs_bootstrap"] is False
    assert "prerequisite" in body["steps"][1]["detail"]


def test_a_session_keeps_its_recorded_target_after_the_environment_moves():
    recorded = {"type": "ssh", "host": "a"}
    assert runtime._same_target(recorded, {"type": "ssh", "host": "a"})
    assert runtime._same_target({**{"type": "kubernetes", "namespace": "n"}, "pod": "p-1"}, {"type": "kubernetes", "namespace": "n"})
    assert not runtime._same_target(recorded, {"type": "ssh", "host": "b"})
    assert runtime._same_target({**recorded, "path": ["/x"]}, {**recorded, "path": ["/y"], "auto_bootstrap": True})
    kube = {"type": "kubernetes", "context": "c", "namespace": "n"}
    assert not runtime._same_target(kube, {"type": "kubernetes", "namespace": "n"}), "a cleared context is another cluster"
    assert runtime._python_too_old("3.9.18") and not runtime._python_too_old("3.10.0") and not runtime._python_too_old("3.13.0rc1")


@pytest.mark.asyncio
async def test_add_never_replaces_an_existing_name(dashboard):
    client, app = dashboard
    headers = {"Origin": client.origin}
    r = await client.put("/api/environments/box?create=1", json={"type": "ssh", "host": "other"}, headers=headers)
    assert r.status == 409


KUBE = {"type": "kubernetes", "namespace": "dev", "selector": "app=ws", "container": "ws"}
LINKS = {"Grafana": "https://grafana.example.com/d/x?ns={namespace}&pod={pod}",
         "Logs": "https://logs.example.com/?ctx={context}&q=%7B{session}%7D&raw={\"a\":1}&env={environment}&c={container}"}


@pytest.mark.parametrize("links", [
    ["https://example.com"],
    {"": "https://example.com"},
    {"x" * 41: "https://example.com"},
    {"a=b": "https://example.com"},
    {"a\nb": "https://example.com"},
    {1: "https://example.com"},
    {"a": "javascript:alert(1)"},
    {"a": "grafana.example.com"},
    {"a": "https://example.com/a b"},
    {"a": "https://example.com/{namspace}"},
    {"a": 7},
    {"l%d" % i: "https://example.com" for i in range(9)},
])
def test_bad_links_are_refused(links):
    with pytest.raises(ValueError, match="link"):
        environments.validate("workers", {**KUBE, "links": links})


def test_links_are_for_kubernetes_only():
    with pytest.raises(ValueError, match="link"):
        environments.validate("box", {"type": "ssh", "host": "box", "links": {"a": "https://example.com"}})


def test_saving_an_environment_keeps_its_links_in_order(files):
    environments.save("workers", {**KUBE, "links": LINKS})
    assert list(environments.load()["workers"]["links"].items()) == list(LINKS.items())
    environments.save("workers", {**KUBE, "links": {}})
    assert "links" not in environments.load()["workers"]


def test_links_fill_placeholders_percent_encoded_and_leave_other_braces():
    values = {"namespace": "dev", "pod": "ws-1", "container": "ws", "environment": "workers", "session": "a b/&"}
    assert environments.session_links(LINKS, values) == [
        {"label": "Grafana", "url": "https://grafana.example.com/d/x?ns=dev&pod=ws-1"},
        {"label": "Logs", "url": 'https://logs.example.com/?ctx=&q=%7Ba%20b%2F%26%7D&raw={"a":1}&env=workers&c=ws'}]


def kube_session(rt, configured, **target):
    rt.targets["workers"] = configured
    rt.sessions["one"] = {"name": "one", "environment": "workers", "cwd": "/w", "port": 7690, "connection": "connected",
                          "started_at": 1, "target": {**KUBE, "pod": "ws-7", **target}}


@pytest.mark.asyncio
async def test_a_kubernetes_session_lists_its_links(dashboard):
    client, app = dashboard
    kube_session(app["runtime"], {**KUBE, "links": {"Grafana": "https://g.example.com/{namespace}/{pod}"}})
    entry = await (await client.get("/api/sessions/one")).json()
    assert entry["links"] == [{"label": "Grafana", "url": "https://g.example.com/dev/ws-7"}]


@pytest.mark.asyncio
@pytest.mark.parametrize("configured, target", [
    (KUBE, {}),  # no links configured
    ({**KUBE, "namespace": "other", "links": LINKS}, {}),  # retargeted since the session connected
    ({"type": "ssh", "host": "box"}, {}),  # no longer a Kubernetes environment
])
async def test_a_session_without_links_omits_the_field(dashboard, configured, target):
    client, app = dashboard
    kube_session(app["runtime"], configured, **target)
    assert "links" not in await (await client.get("/api/sessions/one")).json()
