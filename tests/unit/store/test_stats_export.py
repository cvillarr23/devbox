"""The Grafana export: its read token, kept apart from the push installs, and the flat records it serves."""
import json
import os
import stat
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox import redact  # noqa: E402
from devbox.store import settings_registry, stats  # noqa: E402
from devbox.store import stats_collector as collector  # noqa: E402
from devbox.store import stats_export as export  # noqa: E402

INSTALL = {'devbox_version': '0.33.0', 'deploy': 'native', 'platform': 'darwin', 'arch': 'arm64', 'env_types': ['local']}
SESSION = {'role': 'worker', 'agent': 'claude', 'env_type': 'local'}


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_CONFIG', str(tmp_path / 'config.toml'))


def push(name='laptop'):
    collector.set_config({'collect': True})
    token = collector.add(name)
    row = {'day': stats._day(), 'v': 1, 'closed': False,
           'counters': [{'name': 'agent.session', 'fields': SESSION, 'value': 3}],
           'histograms': [{'name': 'perf.status_tick_seconds', 'fields': {}, 'edges': [1, 2], 'counts': [4, 0, 5]}]}
    collector._store_rows(name, {row['day']: {**row, 'install': INSTALL}}, time.time())
    return token


def test_the_token_is_shown_once_and_only_its_hash_is_kept():
    token = export.create()
    path = Path(export._path())
    assert token.startswith('dbxe_') and export.token_ok(token)
    assert token not in path.read_text() and stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert set(export.view()) == {'created'}


def test_only_one_export_token_until_it_is_revoked():
    token = export.create()
    with pytest.raises(ValueError):
        export.create()
    assert export.token_ok(token)
    export.revoke()
    assert not export.token_ok(token) and export.view() is None
    with pytest.raises(export.NoToken):
        export.revoke()


def test_the_export_token_is_not_an_install_and_a_push_token_is_not_an_export_token():
    push_token = push()
    token = export.create()
    assert [i['name'] for i in collector.installs()] == ['laptop']
    assert collector.install_for(token) is None
    for bad in (push_token, None, '', 'dbxe_nope', token + 'x'):
        assert not export.token_ok(bad)


def test_a_token_of_another_scope_is_refused():
    token = export.create()
    path = Path(export._path())
    path.write_text(json.dumps({**json.loads(path.read_text()), 'scope': 'stats.push'}))
    assert not export.token_ok(token)


def test_records_are_flat_one_per_value():
    push()
    found = export.records('laptop', 1)
    common = {'day': stats._day(), 'install': 'laptop', 'devbox_version': '0.33.0'}
    assert found == [
        {**common, 'name': 'agent.session', **SESSION, 'value': 3},
        {**common, 'name': 'perf.status_tick_seconds', 'le': 1, 'value': 4},
        {**common, 'name': 'perf.status_tick_seconds', 'le': None, 'value': 5},
    ]


def test_all_tags_each_install_and_does_not_sum_them():
    push('laptop')
    push('server')
    found = export.records('all', 1)
    sessions = [(r['install'], r['value']) for r in found if r['name'] == 'agent.session']
    assert sessions == [('laptop', 3), ('server', 3)]


def test_this_is_the_collectors_own_rollup():
    stats.count('cli.command', command='todo.list', result='ok')
    found = export.records('this', 1)
    assert found and all(r['install'] == 'this' for r in found)


def test_an_unknown_install_and_a_bad_since():
    with pytest.raises(collector.UnknownInstall):
        export.records('nobody', 1)
    for bad in ('0', '401', 'x'):
        with pytest.raises(ValueError):
            export.records('all', bad)


def test_more_records_than_the_cap_fail(monkeypatch):
    push()
    monkeypatch.setattr(export, 'MAX_RECORDS', 2)
    with pytest.raises(export.TooMany):
        export.records('laptop', 1)


def test_an_export_token_is_redacted():
    token = export.create()
    assert token not in redact.redact('it is %s here' % token)


def exported_skills():
    return sorted((r['skill'], r['value']) for r in export.records('this', 1) if r['name'] == 'agent.skill')


def test_the_export_names_private_skills_only_when_the_setting_allows_it():
    stats.reset_live()
    stats.count_spooled([{'n': 'agent.skill', 'f': {'skill': n}, 'v': 1} for n in ('acme:one', 'mine')],
                        {'role': 'worker', 'family': 'opus'})
    assert exported_skills() == [('other', 2)]
    settings_registry.update({'telemetry.export_skill_names': True})
    assert exported_skills() == [('acme.one', 1), ('mine', 1)]
    stats.reset_live()


def test_model_ids_never_reach_the_export_even_with_skill_names_on(monkeypatch):
    row = {'day': '2026-12-24', 'counters': [{'name': 'agent.tokens', 'value': 5,
                                               'fields': {'family': 'other', 'role': 'worker', 'kind': 'input',
                                                          'model': 'acme/private-deploy', 'price': 'unknown'}}],
           'histograms': []}
    for allowed in (False, True):
        settings_registry.update({'telemetry.export_skill_names': allowed})
        exported = export._exported_rows(collector.THIS, [row])
        assert 'private-deploy' not in json.dumps(exported) and 'price' not in json.dumps(exported)
        assert exported[0]['counters'][0]['value'] == 5
