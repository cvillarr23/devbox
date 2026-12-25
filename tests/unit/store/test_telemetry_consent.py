"""Telemetry consent: the precedence, the lock, and that turning it off drops the buffer."""
import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.store import settings_registry, stats  # noqa: E402


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_CONFIG', str(tmp_path / 'config.toml'))
    monkeypatch.delenv('DO_NOT_TRACK', raising=False)
    monkeypatch.delenv('DEVBOX_TELEMETRY', raising=False)
    return tmp_path


def config(home, text, local=''):
    (home / 'config.toml').write_text(text)
    (home / 'local.toml').write_text(local)


def test_off_by_default():
    assert stats.telemetry_consent() == {'enabled': False, 'source': 'default', 'locked': False}


def test_do_not_track_beats_everything(monkeypatch):
    monkeypatch.setenv('DEVBOX_TELEMETRY', '1')
    monkeypatch.setenv('DO_NOT_TRACK', '1')
    assert stats.telemetry_consent()['source'] == 'DO_NOT_TRACK'
    assert not stats.telemetry_consent()['enabled']


@pytest.mark.parametrize('raw, enabled', [('1', True), ('on', True), ('true', True), ('0', False), ('off', False), ('false', False)])
def test_env_beats_config_and_the_stored_choice(home, monkeypatch, raw, enabled):
    config(home, '[telemetry]\nlocked = true\nenabled = %s\n' % str(not enabled).lower())
    monkeypatch.setenv('DEVBOX_TELEMETRY', raw)
    assert stats.telemetry_consent() == {'enabled': enabled, 'source': 'DEVBOX_TELEMETRY', 'locked': True}


def test_config_enabled_counts_only_when_locked(home):
    config(home, '[telemetry]\nenabled = true\n')
    assert stats.telemetry_consent()['enabled'] is False
    config(home, '[telemetry]\nlocked = true\nenabled = true\n')
    assert stats.telemetry_consent() == {'enabled': True, 'source': 'config.toml', 'locked': True}


def test_local_toml_cannot_lock_or_unlock(home):
    config(home, '[telemetry]\nlocked = true\nenabled = false\n', '[telemetry]\nlocked = false\nenabled = true\n')
    assert stats.telemetry_consent() == {'enabled': False, 'source': 'config.toml', 'locked': True}
    config(home, '', '[telemetry]\nlocked = true\nenabled = true\n')
    assert stats.telemetry_consent()['locked'] is False


def test_stored_choice_is_used_and_private():
    stats.set_consent(True)
    assert stats.telemetry_consent() == {'enabled': True, 'source': 'consent.json', 'locked': False}
    assert stat.S_IMODE(os.stat(stats._consent_path()).st_mode) == 0o600


@pytest.mark.parametrize('setup', ['env', 'dnt', 'lock'])
def test_stored_choice_is_refused_when_something_else_decides(home, monkeypatch, setup):
    if setup == 'env':
        monkeypatch.setenv('DEVBOX_TELEMETRY', '0')
    elif setup == 'dnt':
        monkeypatch.setenv('DO_NOT_TRACK', '1')
    else:
        config(home, '[telemetry]\nlocked = true\nenabled = false\n')
    with pytest.raises(ValueError, match='change it where that is set'):
        stats.set_consent(True)


def test_registry_refuses_telemetry_writes_when_locked(home):
    config(home, '[telemetry]\nlocked = true\n')
    with pytest.raises(ValueError, match='locked'):
        settings_registry.update({'telemetry.push_every': '24h'})
    config(home, '')
    settings_registry.update({'telemetry.push_every': '24h'})
    assert settings_registry.get('telemetry.push_every') == '24h'


def test_off_deletes_the_buffer():
    stats.set_consent(True)
    base = Path(stats._dir())
    (base / 'buffer.jsonl').write_text('x')
    (base / 'buffer-2.gz').write_text('x')
    (base / 'daily.jsonl').write_text('keep')
    stats.set_consent(False)
    assert sorted(p.name for p in base.iterdir() if p.name != 'consent.json') == ['daily.jsonl']
