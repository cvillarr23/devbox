"""The telemetry collector's store: installs and their push tokens, pushed rows, retention and reading."""
import json
import os
import stat
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.store import stats_collector as collector  # noqa: E402

NOW = 1_798_113_600  # 2026-12-24 12:00 UTC
DAY = 86400
TODAY, YESTERDAY = '2026-12-24', '2026-12-23'
INSTALL = {'devbox_version': '0.33.0', 'deploy': 'native', 'platform': 'darwin', 'arch': 'arm64', 'env_types': ['local']}


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    (tmp_path / 'state' / 'sessions').mkdir(parents=True)
    collector._pushes.clear()
    return tmp_path / 'state'


def row(day, sessions=1, **extra):
    return {'day': day, 'v': 1, 'closed': day != TODAY,
            'counters': [{'name': 'agent.session', 'fields': {'role': 'worker', 'agent': 'claude', 'env_type': 'local'},
                          'value': sessions}],
            'histograms': [], **extra}


def push(token, *rows, schema=1, now=NOW):
    return collector.accept_push(token, {'schema': schema, 'install': INSTALL, 'rows': list(rows)}, now=now)


def stored(name):
    path = Path(collector._rows_path(name))
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


def test_names_follow_the_rule_and_this_and_all_are_reserved():
    for bad in ('this', 'all', '', '-lead', 'Upper', 'a' * 33, 'dot.ted', 'a/b', None):
        with pytest.raises(ValueError):
            collector.add(bad)
    assert collector.add('a' * 32).startswith('dbxp_')
    collector.add('laptop-2')
    with pytest.raises(ValueError, match='already exists'):
        collector.add('laptop-2')


def test_installs_json_keeps_only_token_hashes_with_private_modes(state):
    token = collector.add('laptop')
    text = (state / 'stats' / 'installs.json').read_text()
    assert token not in text and token[5:] not in text
    entry = json.loads(text)['installs'][0]
    assert set(entry) == {'name', 'token_sha256', 'scope', 'created', 'last_push', 'last_install'}
    assert entry['scope'] == 'stats.push' and len(entry['token_sha256']) == 64
    push(token, row(TODAY))
    assert mode(state / 'stats' / 'installs.json') == 0o600
    assert mode(collector._rows_path('laptop')) == 0o600
    assert mode(state / 'stats' / 'installs' / 'laptop') == 0o700
    assert mode(state / 'stats') == 0o700


def test_install_for_matches_only_a_known_push_scoped_token():
    token = collector.add('laptop')
    assert collector.install_for(token) == 'laptop'
    for bad in (None, '', 'dbxp_nope', token[5:], token + 'x'):
        assert collector.install_for(bad) is None
    path = collector._registry_path()
    data = json.loads(Path(path).read_text())
    data['installs'][0]['scope'] = 'stats.read'
    Path(path).write_text(json.dumps(data))
    assert collector.install_for(token) is None


def test_a_push_stores_rows_under_the_tokens_install_and_replaces_a_day():
    laptop, server = collector.add('laptop'), collector.add('server')
    reply = push(laptop, row(YESTERDAY), row(TODAY))
    assert reply == {'accepted': [YESTERDAY, TODAY], 'rejected': [], 'min_schema': 1}
    push(laptop, row(TODAY, sessions=5))
    rows = stored('laptop')
    assert [r['day'] for r in rows] == [YESTERDAY, TODAY]
    assert rows[1]['counters'][0]['value'] == 5 and rows[1]['install'] == INSTALL
    assert stored('server') == [] and server
    entry = collector.installs()[0]
    assert entry['name'] == 'laptop' and entry['last_push'] == NOW and entry['last_install'] == INSTALL


@pytest.mark.parametrize('bad', [
    {'name': 'no.such.event', 'fields': {}, 'value': 1},
    {'name': 'agent.session', 'fields': {'role': 'worker', 'agent': 'claude', 'env_type': 'local', 'repo': 'x'}, 'value': 1},
    {'name': 'agent.session', 'fields': {'role': 'my-secret-branch', 'agent': 'claude', 'env_type': 'local'}, 'value': 1},
    {'name': 'pr.merged', 'fields': {'role': 'pm'}, 'value': 10**10},
])
def test_a_bad_row_is_rejected_alone_and_changes_no_rows(bad):
    token = collector.add('laptop')
    push(token, row(YESTERDAY))
    before = Path(collector._rows_path('laptop')).read_bytes()
    reply = push(token, {**row(TODAY), 'counters': [bad]})
    assert reply['accepted'] == [] and reply['rejected'][0]['day'] == TODAY and reply['rejected'][0]['reason']
    assert Path(collector._rows_path('laptop')).read_bytes() == before


def test_days_in_the_future_or_older_than_14_days_are_rejected():
    token = collector.add('laptop')
    reply = push(token, row('2026-12-25'), row('2026-12-09'), row('2026-12-10'), row(TODAY), row(TODAY))
    assert reply['accepted'] == ['2026-12-10', TODAY]
    assert [(r['day'], r['reason']) for r in reply['rejected']] == [
        ('2026-12-25', 'day is in the future'), ('2026-12-09', 'day is more than 14 days ago'),
        (TODAY, 'day appears twice in this push')]


def test_envelope_shape_and_caps():
    token = collector.add('laptop')
    for bad in ([], {'schema': 1, 'rows': []}, {'schema': 1, 'install': INSTALL, 'rows': [], 'name': 'server'},
                {'schema': '1', 'install': INSTALL, 'rows': []}, {'schema': 1, 'install': INSTALL, 'rows': {}},
                {'schema': 1, 'install': {**INSTALL, 'hostname': 'box'}, 'rows': []}):
        with pytest.raises(collector.BadEnvelope):
            collector.accept_push(token, bad, now=NOW)
    with pytest.raises(collector.TooLarge):
        push(token, *[row(TODAY)] * 15)
    many = {**row(TODAY), 'counters': row(TODAY)['counters'] * 2001}
    with pytest.raises(collector.TooLarge):
        push(token, many)
    assert stored('laptop') == []


def test_a_schema_below_min_schema_rejects_every_row():
    token = collector.add('laptop')
    reply = push(token, row(TODAY), schema=0)
    assert reply['accepted'] == [] and 'schema 0' in reply['rejected'][0]['reason']


def test_a_revoked_token_cant_push_and_revoke_keeps_rows():
    token = collector.add('laptop')
    push(token, row(TODAY))
    collector.revoke('laptop')
    with pytest.raises(collector.UnknownToken):
        push(token, row(TODAY))
    assert collector.install_for(token) is None
    assert stored('laptop') and collector.installs()[0]['token'] is False
    with pytest.raises(collector.UnknownInstall):
        collector.revoke('laptop')


def test_forget_deletes_the_folder_and_the_token_unless_kept(state):
    kept, gone = collector.add('kept'), collector.add('gone')
    push(kept, row(TODAY))
    push(gone, row(TODAY))
    collector.forget('kept', keep_token=True)
    collector.forget('gone')
    assert not (state / 'stats' / 'installs' / 'kept').exists() and not (state / 'stats' / 'installs' / 'gone').exists()
    assert collector.install_for(kept) == 'kept' and collector.install_for(gone) is None
    assert [i['name'] for i in collector.installs()] == ['kept']
    with pytest.raises(collector.UnknownInstall):
        collector.forget('gone')
    with pytest.raises(ValueError):
        collector.forget('this')


def test_retention_removes_exactly_the_rows_older_than_730_days():
    token = collector.add('laptop')
    old_now = NOW - 730 * DAY  # 2024-12-24
    push(token, row('2024-12-23'), row('2024-12-24'), now=old_now)
    assert collector.prune_all(now=NOW) == ['laptop']
    assert [r['day'] for r in stored('laptop')] == ['2024-12-24']  # exactly 730 days old: kept
    assert collector.prune_all(now=NOW) == []
    push(token, row(TODAY), now=NOW + DAY)  # a write prunes its own install too
    assert [r['day'] for r in stored('laptop')] == [TODAY]


def test_two_concurrent_pushes_leave_a_consistent_file():
    token = collector.add('laptop')
    days = ['2026-12-%02d' % d for d in range(11, 25)]
    errors = []

    def pusher(value):
        try:
            for _ in range(10):
                push(token, *[row(d, sessions=value) for d in days])
        except Exception as e:  # noqa: BLE001 - reported below
            errors.append(e)

    threads = [threading.Thread(target=pusher, args=(v,)) for v in (1, 2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    rows = stored('laptop')
    assert [r['day'] for r in rows] == days
    assert {r['counters'][0]['value'] for r in rows} <= {1, 2}


def test_the_rate_limit_allows_12_pushes_an_hour():
    assert all(collector.allow_push('laptop', NOW + i) is None for i in range(12))
    assert collector.allow_push('laptop', NOW + 12) == 3589
    assert collector.allow_push('server', NOW + 12) is None
    assert collector.allow_push('laptop', NOW + 3600) is None


def test_config_defaults_and_checks():
    assert collector.config() == {'collect': False, 'pause_until': None, 'min_schema': 1}
    assert collector.set_config({'collect': True})['collect'] is True
    for bad in ({'collect': 'yes'}, {'min_schema': 7}, {'min_schema': True}, {'pause_until': '2000-01-01T00:00:00Z'},
                {'pause_until': 'tomorrow'}, {'other': 1}, {}):
        with pytest.raises(ValueError):
            collector.set_config(bad)
    found = collector.set_config({'pause_until': '2999-01-01T00:00:00Z'})
    assert found == {'collect': True, 'pause_until': '2999-01-01T00:00:00Z', 'min_schema': 1}
    token = collector.add('laptop')
    assert push(token, row(TODAY))['pause_until'] == '2999-01-01T00:00:00Z'
    assert collector.set_config({'pause_until': None})['pause_until'] is None


def test_report_reads_one_install_or_all_summed():
    laptop, server = collector.add('laptop'), collector.add('server')
    push(laptop, row(YESTERDAY, sessions=2), row(TODAY, sessions=1))
    push(server, row(TODAY, sessions=4))
    found = collector.report('laptop', 2, now=NOW)
    assert found['install'] == 'laptop' and [d['day'] for d in found['days']] == [YESTERDAY, TODAY]
    assert found['summary']['sessions']['total'] == 3
    assert collector.report('server', 2, now=NOW)['summary']['sessions']['total'] == 4
    assert collector.report('all', 2, now=NOW)['summary']['sessions']['total'] == 7  # this install has none
    assert collector.report('this', 2, now=NOW)['summary']['sessions']['total'] == 0
    collector.add('fresh')
    assert collector.report('fresh', 2, now=NOW)['summary']['sessions']['total'] == 0
    for unknown in ('nobody', '../x'):
        with pytest.raises(collector.UnknownInstall):
            collector.report(unknown, 2, now=NOW)


def test_the_collector_stays_out_of_the_helper_bundle():
    from devbox.install import bootstrap
    assert 'devbox/store/stats_collector.py' not in bootstrap.BUNDLE_APP_FILES


def _counter(name, value, **fields):
    return {'name': name, 'fields': fields, 'value': value}


def _hist(name, counts, edges, **fields):
    return {'name': name, 'fields': fields, 'edges': list(edges), 'counts': counts}


def _fixture_row(day, counters, histograms=()):
    return {'day': day, 'v': 1, 'closed': day != TODAY, 'counters': counters, 'histograms': list(histograms)}


def _three_installs():
    """Rows for three installs on two versions, small enough to total by hand."""
    session = lambda n, family, effort, role='worker': _counter(  # noqa: E731
        'agent.session', n, role=role, agent='claude', env_type='local', family=family, effort=effort)
    spawn = lambda counts: _hist('perf.spawn_seconds', counts, (0.5, 1, 2, 5, 10, 30, 60, 120), env_type='local', agent='claude')  # noqa: E731
    rows = {
        'laptop': (INSTALL, [_fixture_row(YESTERDAY, [
            session(2, 'opus', 'high'), session(1, 'sonnet-5', 'low', 'pm'),
            _counter('agent.cost_usd', 3.0, family='opus', role='worker'), _counter('agent.cost_usd', 1.0, family='sonnet-5', role='pm'),
            _counter('pr.merged', 2, role='worker'), _counter('agent.skill', 4, skill='other', family='opus', role='worker'),
            _counter('error.event', 1, kind='stuck'), _counter('ui.feature', 5, feature='pm_rail')],
            [spawn([0, 2, 0, 0, 0, 0, 0, 0, 0])])]),
        'server': (dict(INSTALL, devbox_version='0.32.0'), [_fixture_row(YESTERDAY, [
            session(3, 'opus', 'high'),
            _counter('agent.cost_usd', 6.0, family='opus', role='worker'), _counter('pr.merged', 1, role='worker'),
            _counter('error.event', 2, kind='stuck'), _counter('cli.command', 7, command='todo.add', result='ok')],
            [spawn([0, 0, 2, 0, 0, 0, 0, 0, 0])])]),
        'ci': (INSTALL, [_fixture_row(TODAY, [
            session(4, 'opus', 'max'), _counter('agent.cost_usd', 2.0, family='opus', role='worker'),
            _counter('error.event', 1, kind='stalled')])]),
    }
    for name, (install, installed) in rows.items():
        collector.accept_push(collector.add(name), {'schema': 1, 'install': install, 'rows': installed}, now=NOW)


def test_all_sums_three_installs_with_hand_computed_totals_and_splits():
    _three_installs()
    found = collector.report('all', 2, now=NOW)
    s = found['summary']
    assert s['sessions']['total'] == 2 + 1 + 3 + 4 == 10
    assert s['sessions']['by_family_effort'] == {'opus': {'high': 5, 'max': 4}, 'sonnet-5': {'low': 1}}
    assert s['cost']['usd'] == 3 + 1 + 6 + 2 == 12
    assert s['cost']['by_family_role'] == {'opus': {'worker': 11}, 'sonnet-5': {'pm': 1}}
    assert s['cost']['per_merged_pr'] == 4  # $12 over 3 merged PRs
    assert s['skills'] == {'other': 4}
    assert s['usage'] == {'ui': {'pm_rail': 5}, 'cli': {'todo.add': 7}, 'mcp': {}}
    assert s['perf']['spawn']['local']['count'] == 4 and s['perf']['terminal_switch'] == {}
    by_version = s['reliability']['by_version']
    assert by_version['0.33.0']['sessions'] == 2 + 1 + 4 and by_version['0.33.0']['counts']['stuck'] == 1
    assert by_version['0.33.0']['counts']['stalled'] == 1 and by_version['0.33.0']['per_100_sessions']['stuck'] == 14.3
    assert by_version['0.32.0']['sessions'] == 3 and by_version['0.32.0']['per_100_sessions']['stuck'] == 66.7
    assert s['reliability']['counts']['stuck'] == 3 and s['reliability']['counts']['stalled'] == 1


def test_one_install_reads_only_its_own_rows():
    _three_installs()
    s = collector.report('server', 2, now=NOW)['summary']
    assert s['sessions']['total'] == 3 and s['cost']['usd'] == 6
    assert list(s['reliability']['by_version']) == ['0.32.0']


def test_a_version_with_no_sessions_and_no_events_is_left_out():
    _three_installs()
    versions = collector.report('all', 2, now=NOW)['summary']['reliability']['by_version']
    assert set(versions) == {'0.33.0', '0.32.0'}  # this gateway's own version has nothing in these rows
