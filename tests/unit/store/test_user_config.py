import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.store import user_config


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.delenv("DEVBOX_CONFIG", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    (tmp_path / ".config/devbox").mkdir(parents=True)
    return tmp_path / ".config/devbox"


def test_local_toml_beats_config_toml_per_key(home):
    (home / "config.toml").write_text('[messages]\nnudge_after = 30\nbatch_window = 10\n[browser]\npaired_device = "a"\n')
    (home / "local.toml").write_text('[messages]\nnudge_after = 5\n')
    assert user_config.section("messages") == {"nudge_after": 5, "batch_window": 10}
    assert user_config.section("browser") == {"paired_device": "a"}


def test_missing_local_toml_changes_nothing(home):
    (home / "config.toml").write_text('[messages]\nnudge_after = 30\n')
    assert user_config.section("messages") == {"nudge_after": 30}


def test_local_toml_alone_works(home):
    (home / "local.toml").write_text('[messages]\nnudge_after = 5\n')
    assert user_config.section("messages") == {"nudge_after": 5}


def test_broken_local_toml_keeps_config_toml(home):
    (home / "config.toml").write_text('[messages]\nnudge_after = 30\n')
    (home / "local.toml").write_text("[messages\n")
    assert user_config.section("messages") == {"nudge_after": 30}


def test_local_toml_follows_devbox_config(home, tmp_path, monkeypatch):
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.setenv("DEVBOX_CONFIG", str(other / "config.toml"))
    (home / "local.toml").write_text('[messages]\nnudge_after = 1\n')
    (other / "local.toml").write_text('[messages]\nnudge_after = 2\n')
    assert user_config.section("messages") == {"nudge_after": 2}


def test_provider_tables_write_and_read_back_beside_other_tables(home):
    (home / "local.toml").write_text('[messages]\nnudge_after = 5\n')
    user_config.write_local({"providers": {"opencode-go": {"label": "OpenCode Go", "context": 1000000},
                                           "my.box": {"key": "env:K"}}})
    assert user_config.section("providers") == {"opencode-go": {"label": "OpenCode Go", "context": 1000000},
                                                "my.box": {"key": "env:K"}}
    assert user_config.section("messages") == {"nudge_after": 5}
    assert '[providers."my.box"]' in (home / "local.toml").read_text()
    user_config.write_local({"providers": {"my.box": None}})
    assert list(user_config.section("providers")) == ["opencode-go"]


def test_a_nested_table_outside_providers_is_still_refused(home):
    (home / "local.toml").write_text('[providers.x]\nkey = "none"\n[browser.nested]\nx = 1\n')
    with pytest.raises(ValueError, match="rewrite safely"):
        user_config.write_local({"messages": {"nudge_after": 5}})
    (home / "local.toml").write_text('[providers.x.deeper]\nkey = "none"\n')
    with pytest.raises(ValueError, match="rewrite safely"):
        user_config.write_local({"messages": {"nudge_after": 5}})
