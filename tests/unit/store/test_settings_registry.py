import asyncio
import os
import signal
import sys
from pathlib import Path

import aiohttp
import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.messaging import messages
from devbox.runtime import runtime
from devbox.gateway import server
from devbox.secrets import secrets_config
from devbox.store import settings_registry
from devbox.runtime import spawn
from devbox.store import user_config

ENV_VARS = ("DEVBOX_DEFAULT_ENVIRONMENT", "DEVBOX_WORKSPACE", "DEVBOX_OPEN_TARGET", "DEVBOX_LOGIN_DAYS", "DEVBOX_NATIVE",
            "DEVBOX_SECRETS_ADDR", "DEVBOX_BAO_ADDR", "VAULT_ADDR", "VAULT_NAMESPACE", "BAO_NAMESPACE", "BAO_ADDR",
            "DEVBOX_SECRETS_PROVIDER", "DEVBOX_SECRETS_NAMESPACE")


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.delenv("DEVBOX_CONFIG", raising=False)
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    (tmp_path / ".config/devbox").mkdir(parents=True)
    return tmp_path / ".config/devbox"


def test_source_precedence_is_env_then_local_then_config_then_default(home, monkeypatch):
    key = "general.open_target"
    assert settings_registry.resolve(key)["source"] == "default"
    (home / "config.toml").write_text('[general]\nopen_target = "remote"\n')
    assert settings_registry.resolve(key) | {"env": None} == {
        "key": key, "value": "remote", "source": "config.toml", "env": None, "read_only": False}
    (home / "local.toml").write_text('[general]\nopen_target = "local"\n')
    assert settings_registry.resolve(key)["value"] == "local"
    assert settings_registry.resolve(key)["source"] == "local.toml"
    monkeypatch.setenv("DEVBOX_OPEN_TARGET", "auto")
    resolved = settings_registry.resolve(key)
    assert (resolved["value"], resolved["source"], resolved["read_only"]) == ("auto", "env", True)


def test_a_bad_value_in_a_layer_is_skipped_not_fatal(home, monkeypatch):
    (home / "config.toml").write_text('[general]\nlogin_days = 7\n')
    (home / "local.toml").write_text('[general]\nlogin_days = "many"\n')
    monkeypatch.setenv("DEVBOX_LOGIN_DAYS", "soon")
    resolved = settings_registry.resolve("general.login_days")
    assert (resolved["value"], resolved["source"]) == (7, "config.toml")


def test_native_install_changes_defaults_only(monkeypatch):
    assert settings_registry.get("general.login_days") == 0
    assert settings_registry.get("general.open_target") == "auto"
    monkeypatch.setenv("DEVBOX_NATIVE", "1")
    assert settings_registry.get("general.login_days") == 365
    assert settings_registry.get("general.open_target") == "local"
    # an installer from before this change still exports them; that wins and is read-only
    monkeypatch.setenv("DEVBOX_LOGIN_DAYS", "30")
    resolved = settings_registry.resolve("general.login_days")
    assert (resolved["value"], resolved["source"], resolved["read_only"]) == (30, "env", True)


def test_update_writes_local_toml_and_null_resets(home):
    restart = settings_registry.update({"general.login_days": 14, "general.default_environment": "work",
                                        "messages.nudge": ["done", "question"], "messages.nudge_after": 5})
    assert restart == ["general.default_environment"]
    text = (home / "local.toml").read_text()
    assert "login_days = 14" in text and 'nudge = ["done", "question"]' in text
    assert user_config.section("messages") == {"nudge": ["done", "question"], "nudge_after": 5}
    assert not (home / "config.toml").exists()
    settings_registry.update({"messages.nudge": None, "messages.nudge_after": None})
    assert user_config.section("messages") == {}
    assert settings_registry.get("general.login_days") == 14


def test_update_refuses_env_set_unknown_and_invalid_values_without_writing(home, monkeypatch):
    monkeypatch.setenv("DEVBOX_LOGIN_DAYS", "30")
    for changes in ({"general.login_days": 5}, {"no.such": 1}, {"general.open_target": "moon"},
                    {"messages.nudge": ["gossip"]}, {"messages.nudge_after": -1}, {"messages.nudge_after": True},
                    {"general.workspace": "a\nb"}):
        with pytest.raises(ValueError):
            settings_registry.update({"messages.batch_window": 3, **changes})
    assert not (home / "local.toml").exists()


def test_write_keeps_other_tables_and_refuses_a_file_it_cannot_parse(home):
    (home / "local.toml").write_text('top = 1\n[browser]\npaired_device = "a b\\"c"\n')
    settings_registry.update({"messages.batch_window": 3})
    assert user_config.section("browser") == {"paired_device": 'a b"c'}
    assert user_config.load()["top"] == 1 and user_config.section("messages") == {"batch_window": 3}
    (home / "local.toml").write_text("[messages\n")
    with pytest.raises(ValueError, match="not valid TOML"):
        settings_registry.update({"messages.batch_window": 4})
    assert (home / "local.toml").read_text() == "[messages\n"
    (home / "local.toml").write_text("[browser.nested]\nx = 1\n")
    with pytest.raises(ValueError, match="rewrite safely"):
        settings_registry.update({"messages.batch_window": 4})
    assert (home / "local.toml").read_text() == "[browser.nested]\nx = 1\n"


def test_write_is_atomic_and_private(home, monkeypatch):
    settings_registry.update({"messages.batch_window": 3})
    assert (home / "local.toml").stat().st_mode & 0o777 == 0o600
    monkeypatch.setattr("os.replace", lambda *_: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        settings_registry.update({"messages.batch_window": 9})
    assert user_config.section("messages") == {"batch_window": 3}
    assert [p.name for p in home.iterdir()] == ["local.toml"]


def test_registry_defaults_match_the_code_that_uses_them():
    assert settings_registry.get("messages.nudge_after") == messages.NUDGE_AFTER
    assert settings_registry.get("messages.batch_window") == messages.BATCH_WINDOW
    assert set(settings_registry.MESSAGE_KINDS) >= set(messages.URGENT)


def test_every_registry_env_var_is_documented():
    docs_dir = Path(__file__).resolve().parents[3] / "docs"
    # The configuration reference, plus the guide pages that document a feature's own settings.
    docs = "".join(p.read_text() for p in [docs_dir / "reference/configuration.md", *sorted((docs_dir / "guide").glob("*.md"))])
    for setting in settings_registry.SETTINGS:
        for name in (setting.env, *setting.aliases):
            assert name is None or "`%s`" % name in docs, name
        assert "`%s`" % setting.key in docs, setting.key


def test_every_shown_setting_has_a_label_and_the_api_sends_it(home):
    shown = [s for s in settings_registry.SETTINGS if not s.hidden]
    assert [s.key for s in shown if not s.label.strip()] == []
    described = {f["key"]: f["label"] for section in settings_registry.describe() for f in section["settings"]}
    assert described == {s.key: s.label for s in shown}


def test_sessions_get_the_effective_open_target_unless_env_has_one(home, monkeypatch):
    (home / "local.toml").write_text('[general]\nopen_target = "remote"\n')
    assert spawn.open_target_env({})["DEVBOX_OPEN_TARGET"] == "remote"
    assert spawn.open_target_env({"DEVBOX_OPEN_TARGET": "local"})["DEVBOX_OPEN_TARGET"] == "local"


def test_login_days_and_default_environment_follow_the_registry(home, monkeypatch):
    assert server._login_max_age() is None
    (home / "local.toml").write_text('[general]\nlogin_days = 2\ndefault_environment = "work"\n')
    assert server._login_max_age() == 2 * 86400
    from devbox.store import environments
    assert environments.default_name({"local": {}, "work": {}}) == "work"
    with pytest.raises(ValueError, match="work"):
        environments.default_name({"local": {}})


@pytest_asyncio.fixture
async def dashboard(tmp_path, monkeypatch):
    monkeypatch.setenv("DEVBOX_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DEVBOX_ENVIRONMENTS", str(tmp_path / "environments.yaml"))
    monkeypatch.setenv("DEVBOX_SOCKET", str(tmp_path / "control.sock"))
    app = server.create_app(runtime.Runtime())
    async with TestClient(TestServer(app), headers={"Authorization": "Bearer " + app["token"]}) as client:
        client.origin = str(client.make_url("")).rstrip("/")
        yield client, app


async def patch(client, body):
    return await client.patch("/api/settings", json=body, headers={"Origin": client.origin})


@pytest.mark.asyncio
async def test_api_reads_and_patches_with_sources(dashboard, home, monkeypatch):
    client, _ = dashboard
    monkeypatch.setenv("DEVBOX_LOGIN_DAYS", "30")
    r = await client.get("/api/settings")
    fields = {f["key"]: f for s in (await r.json())["sections"] for f in s["settings"]}
    assert fields["general.login_days"]["source"] == "env" and fields["general.login_days"]["read_only"]
    r = await patch(client, {"messages.nudge_after": 7, "general.default_environment": "work"})
    body = await r.json()
    assert r.status == 200 and body["restart_required"] == ["general.default_environment"]
    assert user_config.section("messages") == {"nudge_after": 7}
    r = await patch(client, {"general.login_days": 1})
    assert r.status == 400 and "DEVBOX_LOGIN_DAYS" in (await r.json())["error"]
    assert (await patch(client, {})).status == 400
    assert (await patch(client, ["x"])).status == 400


@pytest.mark.asyncio
async def test_agents_may_read_but_never_write_over_the_unix_socket(dashboard, home):
    client, app = dashboard
    site = web.UnixSite(client.server.runner, app["socket"])
    await site.start()
    try:
        async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=app["socket"])) as unix:
            async with unix.get("http://devbox/api/settings") as r:
                assert r.status == 200
            async with unix.patch("http://devbox/api/settings", json={"messages.nudge_after": 1},
                                  headers={"Origin": "http://devbox"}) as r:
                assert r.status == 403
    finally:
        await site.stop()
    assert not (home / "local.toml").exists()


@pytest.mark.asyncio
async def test_patch_needs_origin_and_access_when_access_only(dashboard, home):
    client, app = dashboard
    r = await client.patch("/api/settings", json={"messages.nudge_after": 1})
    assert r.status == 403
    app["user_actions"] = "access-only"
    assert (await patch(client, {"messages.nudge_after": 1})).status == 403
    assert (await client.get("/api/settings")).status == 200
    assert not (home / "local.toml").exists()


def test_another_section_is_just_more_entries(home):
    assert [s["name"] for s in settings_registry.describe()][-3:] == ["Updates", "Telemetry", "Secrets"]
    settings_registry.update({"updates.mode": "auto", "updates.notify_pms": False})
    assert user_config.section("updates") == {"mode": "auto", "notify_pms": False}
    with pytest.raises(ValueError):
        settings_registry.update({"updates.notify_pms": "maybe"})


@pytest.mark.parametrize("key,good,bad", [
    ("updates.check_every", ["15m", "6h", "1d"], ["6", "10m", "1w", "h"]),
    ("updates.window", ["", "02:00-05:00", "23:00-01:30"], ["2-5", "24:00-01:00", "02:00-02:00", "02:00"]),
])
def test_update_timing_settings_are_checked(home, key, good, bad):
    setting = settings_registry.BY_KEY[key]
    for value in good:
        assert settings_registry.coerce(setting, value) == value
    for value in bad:
        with pytest.raises(ValueError):
            settings_registry.coerce(setting, value)
    settings_registry.update({key: good[-1]})
    assert settings_registry.get(key) == good[-1]
    with pytest.raises(ValueError):
        settings_registry.update({key: bad[0]})


def test_an_update_setting_from_env_is_read_only(home, monkeypatch):
    monkeypatch.setenv("DEVBOX_UPDATES_MODE", "off")
    assert settings_registry.resolve("updates.mode") == {
        "key": "updates.mode", "value": "off", "source": "env", "env": "DEVBOX_UPDATES_MODE", "read_only": True}
    with pytest.raises(ValueError):
        settings_registry.update({"updates.mode": "auto"})


@pytest.mark.asyncio
async def test_settings_page_and_about(dashboard, monkeypatch):
    client, app = dashboard
    r = await client.get("/settings")
    text = await r.text()
    assert r.status == 200 and 'id="app"' in text and "settings.js" in text
    assert 'window.devboxAppearance={"theme": "graphite", "density": "auto", "mode": null}' in await (await client.get("/page-config.js")).text()
    assert (await client.get("/api/settings/about")).status == 200
    monkeypatch.setenv("DEVBOX_NATIVE", "1")
    r = await client.get("/api/settings/about")
    about = await r.json()
    assert about["install"] == "native" and about["auth_mode"] == "token" and about["token_login"] is True
    assert about["user_actions"] == "all" and "gateway.log" in about["logs"]
    monkeypatch.setattr(server.shutil, "which", lambda name: "/usr/bin/claude" if name == "claude" else None)
    about = await (await client.get("/api/settings/about")).json()
    assert about["agents"] == {"claude": {"installed": True}, "codex": {"installed": False}, "pi": {"installed": False}}
    assert app["token"] not in await r.text() and app["token"] not in await (await client.get("/api/settings")).text()


@pytest.mark.asyncio
async def test_a_theme_saved_before_modes_still_reaches_the_page(dashboard, home):
    client, _ = dashboard
    (home / "local.toml").write_text('[appearance]\ntheme = "light"\n')
    text = await (await client.get("/page-config.js")).text()
    assert 'window.devboxAppearance={"theme": "light", "density": "auto", "mode": null}' in text
    settings_registry.update({"appearance.theme": "grove", "appearance.mode": "dark"})
    text = await (await client.get("/page-config.js")).text()
    assert 'window.devboxAppearance={"theme": "grove", "density": "auto", "mode": "dark"}' in text
    with pytest.raises(ValueError):
        settings_registry.update({"appearance.mode": "sepia"})


@pytest.mark.asyncio
async def test_restart_is_a_dashboard_user_action_that_ends_the_process(dashboard, monkeypatch):
    client, app = dashboard
    killed = []
    monkeypatch.setattr(server.os, "kill", lambda pid, sig: killed.append((pid, sig)))
    r = await client.post("/api/settings/restart", json={})
    assert r.status == 403 and killed == []
    r = await client.post("/api/settings/restart", json={}, headers={"Origin": client.origin})
    assert r.status == 200 and await r.json() == {"restarting": True}
    await asyncio.sleep(1.2)
    assert killed == [(os.getpid(), signal.SIGTERM)]
    app["user_actions"] = "access-only"
    assert (await client.post("/api/settings/restart", json={}, headers={"Origin": client.origin})).status == 403


@pytest.mark.asyncio
async def test_rotate_token_replaces_the_file_and_signs_this_browser_in(dashboard):
    client, app = dashboard
    old = app["token"]
    r = await client.post("/api/settings/rotate-token", json={}, headers={"Origin": client.origin})
    assert r.status == 200
    new = app["token"]
    assert new != old and len(new) >= 24 and app["token_file"].read_text() == new
    assert app["token_file"].stat().st_mode & 0o777 == 0o600
    assert new not in await r.text()
    assert r.cookies[server.COOKIE].value == new
    client.session.cookie_jar.clear()  # without the cookie this browser just received, the old token is dead
    r = await client.get("/api/settings", headers={"Authorization": "Bearer " + old})
    assert r.status == 401
    assert (await client.get("/api/settings", headers={"Authorization": "Bearer " + new})).status == 200


@pytest.mark.asyncio
async def test_agents_cannot_rotate_the_token_or_restart(dashboard):
    client, app = dashboard
    site = web.UnixSite(client.server.runner, app["socket"])
    await site.start()
    old = app["token"]
    try:
        async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=app["socket"])) as unix:
            for path in ("/api/settings/rotate-token", "/api/settings/restart"):
                async with unix.post("http://devbox" + path, json={}, headers={"Origin": "http://devbox"}) as r:
                    assert r.status == 403
    finally:
        await site.stop()
    assert app["token"] == old


def test_agent_toggles_follow_the_registry(home, monkeypatch):
    from devbox.install import bootstrap
    assert bootstrap.remote_control_enabled() is True and bootstrap.claude_in_chrome_enabled() is True
    (home / "local.toml").write_text("[agents]\nclaude_remote_control = false\n")
    assert bootstrap.remote_control_enabled() is False
    monkeypatch.setenv("DEVBOX_CLAUDE_REMOTE_CONTROL", "1")
    assert bootstrap.remote_control_enabled() is True
    monkeypatch.setenv("DEVBOX_CLAUDE_IN_CHROME", "off")
    assert bootstrap.claude_in_chrome_enabled() is False


def test_a_new_env_name_beats_its_alias_which_beats_the_files(home):
    (home / "local.toml").write_text('[secrets]\naddr = "http://file:8200"\n')
    assert settings_registry.resolve("secrets.addr", {})["source"] == "local.toml"
    old = settings_registry.resolve("secrets.addr", {"DEVBOX_BAO_ADDR": "http://old:8200"})
    assert (old["value"], old["env"], old["read_only"]) == ("http://old:8200", "DEVBOX_BAO_ADDR", True)
    both = {"DEVBOX_BAO_ADDR": "http://old:8200", "DEVBOX_SECRETS_ADDR": "http://new:8200"}
    assert settings_registry.resolve("secrets.addr", both)["env"] == "DEVBOX_SECRETS_ADDR"
    with pytest.raises(ValueError, match="set by DEVBOX_BAO_ADDR"):
        settings_registry.update({"secrets.addr": "http://x:8200"}, {"DEVBOX_BAO_ADDR": "http://old:8200"})


def test_a_bad_alias_value_lets_the_next_layer_show_through(home):
    assert settings_registry.get("secrets.oidc_role", {"DEVBOX_BAO_ROLE": "a b"}) == "admin"
    assert settings_registry.get("secrets.oidc_mount", {"DEVBOX_BAO_MOUNT": "/google/"}) == "/google/"


def test_ambient_vault_variables_sit_below_the_files(home):
    ambient = {"VAULT_ADDR": "https://vault.example.com:8200", "VAULT_NAMESPACE": "team-a"}
    assert settings_registry.get("secrets.addr", ambient) == ""
    assert settings_registry.get("secrets.namespace", ambient) == "team-a"
    (home / "local.toml").write_text('[secrets]\nprovider = "vault"\n')
    assert settings_registry.get("secrets.addr", ambient) == "https://vault.example.com:8200"
    (home / "local.toml").write_text('[secrets]\nprovider = "vault"\naddr = "http://file:8200"\nnamespace = ""\n')
    assert settings_registry.get("secrets.addr", ambient) == "http://file:8200"
    assert settings_registry.get("secrets.namespace", ambient) == ""


def test_trial_env_resolves_as_before(home):
    """Trial sets BAO_ADDR, DEVBOX_BAO_ADDR and DEVBOX_BAO_K8S_ROLE and has no [secrets] config."""
    trial = {"BAO_ADDR": "http://openbao.openbao.svc:8200", "DEVBOX_BAO_ADDR": "https://bao.example.com",
             "DEVBOX_BAO_K8S_ROLE": "devbox-trial", "DEVBOX_BAO_BROKER_URL": "http://bao-broker-api.bao-broker.svc:8080"}
    assert secrets_config.provider(trial) == "openbao" and secrets_config.label(trial) == "OpenBao"
    assert secrets_config.addr(trial) == "https://bao.example.com"
    assert secrets_config.elevation_addr(trial) == "http://openbao.openbao.svc:8200"
    assert settings_registry.get("secrets.k8s_role", trial) == "devbox-trial"
    assert secrets_config.headers("t", trial) == {"X-Vault-Token": "t"}
    assert secrets_config.elevation_addr({}) == "http://openbao.openbao.svc:8200"
    assert secrets_config.elevation_addr({"DEVBOX_BAO_ADDR": "http://b:8200/"}) == "http://b:8200"
    assert secrets_config.elevation_addr({"DEVBOX_SECRETS_PROVIDER": "vault"}) == ""


def test_sessions_get_the_secrets_address_and_namespace_unless_env_has_them(home):
    assert spawn.secrets_env({}) == {}
    (home / "local.toml").write_text('[secrets]\naddr = "https://vault.example.com"\nnamespace = "team-a"\n')
    assert spawn.secrets_env({}) == {"BAO_ADDR": "https://vault.example.com", "VAULT_ADDR": "https://vault.example.com",
                                     "BAO_NAMESPACE": "team-a", "VAULT_NAMESPACE": "team-a"}
    trial = spawn.secrets_env({"BAO_ADDR": "http://openbao.openbao.svc:8200"})
    assert trial["BAO_ADDR"] == trial["VAULT_ADDR"] == "http://openbao.openbao.svc:8200"


def test_doctor_checks_the_providers_cli(home, monkeypatch):
    from devbox.install import diagnostics
    monkeypatch.setattr(diagnostics.shutil, "which", lambda name: None)
    monkeypatch.setattr(diagnostics.sys, "platform", "linux")
    tools = diagnostics.report()["tools"]
    assert "bao" in tools and "vault" not in tools and "BAO_VERSION" in tools["bao"]["hint"]
    (home / "local.toml").write_text('[secrets]\nprovider = "vault"\n')
    tools = diagnostics.report()["tools"]
    assert "vault" in tools and "bao" not in tools and "BUSL-1.1" in tools["vault"]["hint"]
    monkeypatch.setattr(diagnostics.sys, "platform", "darwin")
    assert diagnostics.report()["tools"]["vault"]["hint"] == "brew install hashicorp/tap/vault"


def test_widget_layout_default_is_hidden_validated_and_merged_by_level(home):
    key = "widgets.layout"
    assert settings_registry.hidden_values() == {key: {}, "sessions.layouts": {}, "telemetry.enabled": False}
    assert all(s["key"] != key for sec in settings_registry.describe() for s in sec["settings"])
    worker = {"order": ["needs", "notes"], "hidden": ["usage"], "closed": {"notes": True}}
    settings_registry.update({key: {"worker": worker}})
    settings_registry.update({key: {"pm": {"order": ["notes"]}}})  # another device's save keeps the worker level
    assert settings_registry.get(key) == {"worker": worker, "pm": {"order": ["notes"]}}
    assert settings_registry.resolve(key)["source"] == "local.toml"
    settings_registry.update({key: {"worker": None}})
    assert settings_registry.get(key) == {"pm": {"order": ["notes"]}}
    settings_registry.update({key: None})
    assert settings_registry.get(key) == {}


@pytest.mark.parametrize("bad", [{"other": {}}, {"pm": {"order": "notes"}}, {"pm": {"closed": {"a": "yes"}}},
                                 {"pm": {"hidden": [""]}}, {"pm": {"extra": 1}}, "not json", {"pm": {"order": ["x" * 20000]}}])
def test_widget_layout_default_refuses_a_bad_shape(home, bad):
    with pytest.raises(ValueError):
        settings_registry.update({"widgets.layout": bad})
    assert settings_registry.get("widgets.layout") == {}


def test_concurrent_layout_saves_for_different_levels_both_land(home):
    import threading
    for _ in range(20):
        settings_registry.update({"widgets.layout": None})
        threads = [threading.Thread(target=settings_registry.update, args=({"widgets.layout": {level: {"order": [level]}}},))
                   for level in ("worker", "pm")]
        [t.start() for t in threads]
        [t.join() for t in threads]
        assert set(settings_registry.get("widgets.layout")) == {"worker", "pm"}


def test_context_levels_default_to_150k_and_250k_tokens():
    assert settings_registry.get("sessions.context_warn_tokens") == 150_000
    assert settings_registry.get("sessions.context_high_tokens") == 250_000
    assert "sessions.context_warn" not in settings_registry.BY_KEY  # the old percent keys are gone
    assert "sessions.context_high" not in settings_registry.BY_KEY


def test_context_window_is_auto_a_token_count_or_refused():
    setting = settings_registry.BY_KEY["sessions.context_window"]
    assert settings_registry.get("sessions.context_window") == "auto"
    assert settings_registry.coerce(setting, "1000000") == "1000000"
    with pytest.raises(ValueError):
        settings_registry.coerce(setting, "huge")


def test_autocompact_defaults_to_250k_for_workers_and_off_for_a_pm():
    assert settings_registry.get("sessions.autocompact") == "250k"
    assert settings_registry.get("sessions.autocompact_pm") == "off"
    for key in ("sessions.autocompact", "sessions.autocompact_pm"):
        setting = settings_registry.BY_KEY[key]
        assert settings_registry.coerce(setting, " 300k ") == "300k" and settings_registry.coerce(setting, "off") == "off"
        for bad in ("50k", "2m", "lots"):
            with pytest.raises(ValueError):
                settings_registry.coerce(setting, bad)


def test_no_visible_setting_writes_the_consent_value(home):
    """The Settings page renders every visible setting as a control. A visible telemetry.enabled would write a
    value that the consent read ignores unless locked, so flipping it would do nothing."""
    visible = {f["key"] for section in settings_registry.describe() for f in section["settings"]}
    assert "telemetry.enabled" not in visible and "telemetry.push_every" in visible
    with pytest.raises(ValueError, match="consent"):
        settings_registry.update({"telemetry.enabled": True})


@pytest.mark.parametrize("key,good,bad", [
    ("dotfiles.path", ["", "/srv/dots", "~/dev/dotfiles"], ["dots", "~ada/dots", "../dots"]),
    ("dotfiles.installer", ["", "install.sh", "scripts/work.sh"], ["/bin/sh", "../run", "a/../../run", "~/run"]),
    ("dotfiles.installer_args", ["", "--only 'a b'"], ["--only 'a b"]),
])
def test_dotfiles_settings_are_checked(key, good, bad):
    setting = settings_registry.BY_KEY[key]
    for value in good:
        assert settings_registry.coerce(setting, value) == value
    for value in bad:
        with pytest.raises(ValueError, match=key):
            settings_registry.coerce(setting, value)
