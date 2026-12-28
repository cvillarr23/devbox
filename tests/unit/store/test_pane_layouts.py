"""Pane layouts for new sessions: validation, the per-kind choice, the setting and the session record."""
import json
from pathlib import Path

import pytest

from devbox.agents import agent_state
from devbox.store import pane_layouts
from devbox.store import settings_registry

LOGS = {'agent_width': 60, 'side': [{'command': ''}, {'command': 'tail -f app.log'}]}


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.delenv('DEVBOX_CONFIG', raising=False)
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    (tmp_path / '.config/devbox').mkdir(parents=True)
    return tmp_path / '.config/devbox'


def test_by_default_a_child_gets_one_pane_and_the_others_three():
    assert pane_layouts.spec_for({}, 'child')['side'] == []
    for kind in ('pm', 'manual'):
        assert len(pane_layouts.spec_for({}, kind)['side']) == 2


def test_the_kind_of_a_new_session():
    assert pane_layouts.kind_of('', None) == 'manual'
    assert pane_layouts.kind_of('pm-web:0', None) == 'child'
    assert pane_layouts.kind_of('pm-web:0', 'ticket') == 'child'
    assert pane_layouts.kind_of('pm-web:0', 'pm') == 'pm'
    assert pane_layouts.kind_of('', 'pm') == 'pm'


def test_a_custom_layout_is_used_for_the_kind_that_names_it():
    setting = pane_layouts.parse_setting(json.dumps({'child': 'logs', 'custom': {'logs': LOGS}}))
    assert pane_layouts.spec_for(setting, 'child') == LOGS
    assert pane_layouts.spec_for(setting, 'manual') == pane_layouts.spec_for({}, 'manual')


@pytest.mark.parametrize('value,reason', [
    ('{', 'JSON'),
    ([], 'only child, pm, manual and custom'),
    ({'worker': 'one'}, 'only child, pm, manual and custom'),
    ({'child': 'nope'}, 'child uses an unknown layout nope'),
    ({'custom': []}, 'custom'),
    ({'custom': {'one': LOGS}}, 'one is a built-in'),
    ({'custom': {'a/b': LOGS}}, 'letters'),
    ({'custom': {'x': {**LOGS, 'agent': False}}}, 'only agent_width and side'),
    ({'custom': {'x': {**LOGS, 'agent_width': 20}}}, 'agent_width'),
    ({'custom': {'x': {**LOGS, 'agent_width': 100}}}, 'agent_width'),
    ({'custom': {'x': {**LOGS, 'side': [{}] * 5}}}, 'at most 4'),
    ({'custom': {'x': {**LOGS, 'side': [{'command': 'a\nb'}]}}}, 'one line'),
    ({'custom': {'x': {**LOGS, 'side': [{'command': 'a' * 1001}]}}}, '1000'),
    ({'custom': {'x': {**LOGS, 'side': [{'cwd': '/'}]}}}, 'only a command'),
    ({'custom': {'n%d' % i: LOGS for i in range(21)}}, 'at most 20'),
])
def test_an_invalid_setting_is_refused_with_a_reason(value, reason):
    with pytest.raises(ValueError, match=reason):
        pane_layouts.parse_setting(value)


def test_the_settings_page_gets_the_reason(home):
    with pytest.raises(ValueError, match='sessions.layouts must be .*unknown layout gone'):
        settings_registry.update({'sessions.layouts': {'child': 'gone'}})
    assert not (home / 'local.toml').exists()


def test_the_setting_is_saved_and_read_back(home):
    settings_registry.update({'sessions.layouts': {'pm': 'logs', 'custom': {'logs': LOGS}}})
    assert settings_registry.get('sessions.layouts') == {'pm': 'logs', 'custom': {'logs': LOGS}}
    assert settings_registry.hidden_values()['sessions.layouts']['pm'] == 'logs'


def test_a_hand_edited_invalid_value_falls_back_to_the_defaults(home):
    (home / 'local.toml').write_text('[sessions]\nlayouts = "{\\"child\\": \\"gone\\"}"\n')
    assert pane_layouts.spec_for(settings_registry.get('sessions.layouts'), 'child')['side'] == []


def test_the_record_round_trips_and_a_bad_or_missing_one_is_none(home, tmp_path):
    assert agent_state.read_panes('a') is None
    agent_state.write_panes('a', LOGS)
    assert agent_state.read_panes('a') == LOGS
    (tmp_path / 'state/sessions/a/panes.json').write_text('{"side": "nope"}')
    assert agent_state.read_panes('a') is None
