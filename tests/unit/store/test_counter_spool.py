"""The spool: counters that in-session code leaves for the gateway, and the rule that only the gateway counts."""
import ast
import json
import os
import stat
import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[3] / 'app'
sys.path.insert(0, str(APP))
from devbox.install import bootstrap  # noqa: E402
from devbox.store import counter_spool, stats  # noqa: E402
from devbox.store import devbox_store as store  # noqa: E402

NOW = 1_798_113_600  # 2026-12-24 12:00 UTC


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    Path(store.session_dir('w')).mkdir(parents=True)
    stats.reset_live()
    return tmp_path


def test_a_spooled_counter_is_private_taken_once_and_counted_after_a_tick():
    counter_spool.append('w', 'agent.compact', role='pm')
    counter_spool.append('w', 'agent.compact', role='pm')
    path = Path(store.session_dir('w')) / 'telemetry.jsonl'
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    stats.count_spooled(counter_spool.take('w'))
    assert counter_spool.take('w') == [] and path.read_text() == ''
    row = stats.report(1)['days'][0]
    assert [(c['name'], c['fields'], c['value']) for c in row['counters']] == [('agent.compact', {'role': 'pm'}, 2)]


def test_the_spool_stops_at_its_cap_and_survives_junk(monkeypatch):
    monkeypatch.setattr(counter_spool, 'MAX_BYTES', 200)
    for _ in range(50):
        counter_spool.append('w', 'agent.compact', role='pm')
    path = Path(store.session_dir('w')) / 'telemetry.jsonl'
    assert path.stat().st_size < 200 + 100
    path.write_text('not json\n[1]\n' + json.dumps({'n': 3, 'f': {}}) + '\n' + path.read_text())
    taken = counter_spool.take('w')
    assert taken and all(set(r) == {'n', 'f', 'v'} for r in taken)
    counter_spool.append('missing-session', 'agent.compact')  # never raises


def test_taking_the_spool_of_an_ended_session_does_not_bring_its_folder_back():
    """The status hub takes every session's spool on a worker thread, so a take can land just after a kill."""
    assert counter_spool.take('gone') == []
    assert not Path(store.session_dir('gone')).exists()


def test_spooled_counters_the_catalog_refuses_are_dropped_and_a_flood_is_cut(monkeypatch):
    monkeypatch.setattr(stats, 'MAX_SPOOLED', 2)
    stats.count_spooled([{'n': 'nope', 'f': {}, 'v': 1}, 'x', {'n': 'agent.compact', 'f': {'role': 'pm'}}, {'n': 'agent.compact', 'f': {'role': 'pm'}}])
    stats.count_spooled('not a list')
    counted = {(c['name'], tuple(c['fields'].values())): c['value'] for c in stats.report(1)['days'][0]['counters']}
    assert counted == {('telemetry.dropped', ('unknown_event',)): 1, ('telemetry.dropped', ('bad_request',)): 1,
                       ('telemetry.dropped', ('cap',)): 2}


def test_the_gateway_fills_role_and_family_and_keeps_a_private_skills_name():
    for skill in ('devbox:devbox-msg', 'superpowers:brainstorming', 'acme:secret-sauce', 'my-private-skill'):
        counter_spool.append('w', 'agent.skill', skill=skill)
    stats.count_spooled(counter_spool.take('w'), {'role': 'pm', 'family': 'opus-5-5', 'agent': 'ignored'})
    row = stats.report(1)['days'][0]
    counted = {(c['name'], c['fields']['skill'], c['fields']['role'], c['fields']['family']): c['value'] for c in row['counters']}
    assert counted == {('agent.skill', 'devbox-msg', 'pm', 'opus-5-5'): 1, ('agent.skill', 'superpowers.brainstorming', 'pm', 'opus-5-5'): 1,
                       ('agent.skill', 'acme.secret-sauce', 'pm', 'opus-5-5'): 1,
                       ('agent.skill', 'my-private-skill', 'pm', 'opus-5-5'): 1}


def test_a_spooled_field_wins_over_the_context():
    counter_spool.append('w', 'agent.compact', role='worker')
    stats.count_spooled(counter_spool.take('w'), {'role': 'pm'})
    assert [c['fields'] for c in stats.report(1)['days'][0]['counters']] == [{'role': 'worker'}]


AGENT_SIDE = ('devbox-status', 'devbox/cli/mcp_server.py', 'devbox/cli/cli.py', 'devbox/cli/devbox_status.py', 'devbox/remote/remote.py',
              'devbox/store/counter_spool.py')
FORBIDDEN = ('aiohttp', 'requests', 'httpx')


def imported(path):
    tree = ast.parse(path.read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            yield from ((node.module or '') + '.' + a.name for a in node.names)


def test_agent_side_code_imports_no_telemetry_or_network_client():
    for name in AGENT_SIDE:
        for module in imported(APP / name):
            assert not any(part in FORBIDDEN or part.startswith('telemetry') for part in module.split('.')), (name, module)


def test_the_helper_bundle_has_the_spool_and_none_of_the_gateway_telemetry_code():
    bundled = set(bootstrap.BUNDLE_APP_FILES)
    assert 'devbox/store/counter_spool.py' in bundled
    assert not {n for n in bundled if 'telemetry' in n or n.endswith(('store/stats.py', 'store/stats_collector.py', 'store/stats_export.py'))}


def test_a_spooled_histogram_sample_is_bucketed(monkeypatch):
    counter_spool.append('w', 'perf.spawn_seconds', 3.5, env_type='local', agent='claude')
    counter_spool.append('w', 'perf.spawn_seconds', 2, env_type='local', agent='claude')  # on an edge: the lower bucket
    stats.count_spooled(counter_spool.take('w'))
    (hist,) = stats.report(1)['days'][0]['histograms']
    assert hist['name'] == 'perf.spawn_seconds' and hist['fields'] == {'env_type': 'local', 'agent': 'claude'}
    assert hist['counts'][2] == 1 and hist['counts'][3] == 1 and sum(hist['counts']) == 2
