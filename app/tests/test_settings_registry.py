import sys
from pathlib import Path

import aiohttp
import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import messages
import runtime
import server
import settings_registry
import spawn
import user_config

ENV_VARS = ("DEVBOX_DEFAULT_ENVIRONMENT", "DEVBOX_WORKSPACE", "DEVBOX_OPEN_TARGET", "DEVBOX_LOGIN_DAYS", "DEVBOX_NATIVE")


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
    docs = (Path(__file__).resolve().parents[2] / "docs/configuration.md").read_text()
    for setting in settings_registry.SETTINGS:
        assert setting.env is None or "`%s`" % setting.env in docs
        assert "`%s`" % setting.key in docs, setting.key


def test_sessions_get_the_effective_open_target_unless_env_has_one(home, monkeypatch):
    (home / "local.toml").write_text('[general]\nopen_target = "remote"\n')
    assert spawn.open_target_env({})["DEVBOX_OPEN_TARGET"] == "remote"
    assert spawn.open_target_env({"DEVBOX_OPEN_TARGET": "local"})["DEVBOX_OPEN_TARGET"] == "local"


def test_login_days_and_default_environment_follow_the_registry(home, monkeypatch):
    assert server._login_max_age() is None
    (home / "local.toml").write_text('[general]\nlogin_days = 2\ndefault_environment = "work"\n')
    assert server._login_max_age() == 2 * 86400
    import environments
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
    assert [s["name"] for s in settings_registry.describe()][-1] == "Updates"
    settings_registry.update({"updates.mode": "auto", "updates.notify_pms": False})
    assert user_config.section("updates") == {"mode": "auto", "notify_pms": False}
    with pytest.raises(ValueError):
        settings_registry.update({"updates.notify_pms": "yes"})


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
