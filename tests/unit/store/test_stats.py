"""The local stats: per-session sidecars, the tick meter, the daily rollup and its summary."""
import json
import os
import re
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.agents import usage  # noqa: E402
from devbox.store import devbox_store as store  # noqa: E402
from devbox.store import history  # noqa: E402
from devbox.store import stats  # noqa: E402
from devbox.store import telemetry_catalog  # noqa: E402

NOW = 1_798_113_600  # 2026-12-24 12:00 UTC
DAY = 86400
TODAY, YESTERDAY, BEFORE = '2026-12-24', '2026-12-23', '2026-12-22'
TRANSCRIPT = Path(__file__).resolve().parents[2] / 'fixtures/usage/transcript.jsonl'
# Strings the fixture plants where a careless rollup would copy them.
SECRETS = ('alice-fix-login', 'pm-epic-120', 'bob-live', 'pm-live', 'Rate-limit login', 'acme', 'sk-ant-api03-SECRET',
           'ghp_abcdefghijklmnopqrstuvwxyz0123456789', 'alice@example.com', '/home/alice', 'https://', 'conv-alice',
           'conv-old')


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    (tmp_path / 'state' / 'sessions').mkdir(parents=True)
    return tmp_path


def archived(name, ended_at, lifetime, kind='worker', resume=None, sidecar=None, events=(), meta=None):
    folder = Path(history.archive_dir()) / ('%s-%d' % (name, int(ended_at * 1e9)))
    folder.mkdir(parents=True)
    (folder / 'meta.json').write_text(json.dumps({**store.META_DEFAULTS, **(meta or {})}))
    (folder / 'events.jsonl').write_text(''.join(json.dumps(e) + '\n' for e in events))
    if resume:
        (folder / 'resume.json').write_text(json.dumps(resume))
    if sidecar:
        (folder / stats.SIDECAR).write_text(json.dumps({'v': stats.V, **sidecar}))
    history.record(history.entry(folder.name, name, {'uid': name + '-uid', **(meta or {})}, {}, [], kind == 'pm',
                                 ended_at - lifetime, ended_at))
    return folder


def live(name, parent='', sidecar=None):
    folder = Path(store.session_dir(name))
    folder.mkdir(parents=True)
    store.update_meta(name, {'parent': parent, 'title': 'Rate-limit login'})
    if sidecar:
        (folder / stats.SIDECAR).write_text(json.dumps({'v': stats.V, **sidecar}))
    return folder


def spent(cost, family='opus', **counts):
    return {'tokens': {family: {'input': 100, 'output': 50, 'read': 1000, 'write': 10}}, 'cost': {family: cost}, **counts}


def fixture():
    """Two sessions ended yesterday, one today with no sidecar (backfilled from its transcript), and a live PM
    with a live worker. Names, titles, paths and secrets are planted everywhere the rollup must not look."""
    yesterday = NOW - DAY
    archived('alice-fix-login', yesterday, 7200,
             resume={'agent': 'claude', 'session_id': 'conv-alice', 'cwd': '/home/alice/secret-repo'},
             meta={'title': 'Rate-limit login alice@example.com'},
             sidecar={'agent': 'claude', 'env_type': 'ssh', 'days': {YESTERDAY: spent(1.5, failures=2, subagents=1)}},
             events=[{'at': yesterday - 60, 'type': 'stop_failure', 'error': 'sk-ant-api03-SECRET at /home/alice'},
                     {'at': yesterday - 50, 'type': 'stuck', 'action': 'opened', 'command': 'cat /home/alice/.ssh/id'},
                     {'at': yesterday - 40, 'type': 'stuck', 'action': 'cleared'},
                     {'at': yesterday - 30, 'type': 'pr', 'ref': 'acme/web#1', 'to': 'merged', 'title': 'https://x'},
                     {'at': yesterday - 20, 'type': 'pr', 'ref': 'ACME/web#1', 'to': 'merged'},
                     {'at': yesterday - 10, 'type': 'user_action', 'target': 'alice-fix-login:0', 'result': 'failed:offline',
                      'text': 'ghp_abcdefghijklmnopqrstuvwxyz0123456789'},
                     {'at': yesterday - 5, 'type': 'compact', 'trigger': 'auto'}])
    archived('pm-epic-120', yesterday, 90000, kind='pm',
             resume={'agent': 'claude', 'session_id': 'conv-pm', 'cwd': '/home/alice'},
             sidecar={'agent': 'claude', 'env_type': 'local', 'days': {YESTERDAY: spent(3.0), BEFORE: spent(1.0)}},
             events=[{'at': yesterday - 70, 'type': 'context_high', 'child': 'alice-fix-login', 'pct': 80},
                     {'at': yesterday - 65, 'type': 'pr', 'ref': 'acme/web#2', 'to': 'merged', 'child': 'alice-fix-login'},
                     {'at': yesterday - 60, 'type': 'user_action', 'target': 'alice-fix-login:0', 'result': 'failed:offline'}])
    cwd = '/home/alice/old-repo'
    transcript = Path(usage.transcript_path({'session_id': 'conv-old', 'cwd': cwd}))
    transcript.parent.mkdir(parents=True)
    transcript.write_bytes(TRANSCRIPT.read_bytes())
    archived('old-session', NOW - 600, 3600, resume={'agent': 'claude', 'session_id': 'conv-old', 'cwd': cwd})
    live('pm-live')
    live('bob-live', parent='pm-live', sidecar={'agent': 'claude', 'env_type': 'kubernetes',
                                                'days': {TODAY: spent(0.5, family='haiku-4-5', failures=1)}})
    (Path(stats._dir()) / 'perf.json').write_text(json.dumps({YESTERDAY: {'counts': [90, 8, 2, 0, 0, 0, 0, 0, 0], 'failures': 3}}))


def counter(row, name, **fields):
    return sum(c['value'] for c in row['counters'] if c['name'] == name and fields.items() <= c['fields'].items())


def backfill_cost():
    return usage.summarize(str(TRANSCRIPT), keep=False)['cost']


def test_the_rollup_matches_hand_computed_numbers():
    fixture()
    found = stats.report(2, now=NOW)
    yesterday, today = found['days']
    assert [yesterday['day'], today['day']] == [YESTERDAY, TODAY]
    assert yesterday['closed'] and not today['closed']
    assert counter(yesterday, 'agent.session', role='worker', agent='claude', env_type='ssh') == 1
    assert counter(yesterday, 'agent.session', role='pm', agent='claude', env_type='local') == 1
    assert counter(yesterday, 'agent.cost_usd', family='opus', role='worker') == 1.5
    assert counter(yesterday, 'agent.cost_usd', family='opus', role='pm') == 3.0
    assert counter(yesterday, 'agent.tokens', family='opus', kind='read') == 2000
    assert counter(yesterday, 'pr.merged') == 1  # one ref, any case; a child's copy in the PM's log is the child's
    assert counter(yesterday, 'error.event', kind='stop_failure') == 1
    assert counter(yesterday, 'error.event', kind='stuck') == 1  # opened, not cleared
    assert counter(yesterday, 'error.user_action', result='failed') == 1  # the PM's copy is the same action
    assert counter(yesterday, 'agent.compact', role='worker') == 1
    assert counter(yesterday, 'agent.context_high') == 1
    assert counter(yesterday, 'agent.tool_failures', role='worker') == 2
    assert counter(yesterday, 'error.status_tick') == 3
    assert counter(today, 'agent.session', role='worker', agent='claude', env_type='unknown') == 1
    assert counter(today, 'agent.cost_usd', family='haiku-4-5', role='worker') == 0.5  # bob-live: its PM is live
    assert counter(today, 'agent.cost_usd') == pytest.approx(0.5 + backfill_cost(), abs=1e-4)

    summary = found['summary']
    assert summary['sessions']['total'] == 3
    assert summary['sessions']['by_role'] == {'pm': 1, 'worker': 2}
    # lifetimes 3600, 7200 and 90000 s: the median is halfway into the (3600, 7200] bucket
    assert summary['sessions']['lifetime_seconds']['p50'] == 5400
    assert summary['sessions']['prs_merged'] == 1
    assert summary['cost']['usd'] == pytest.approx(5.0 + backfill_cost(), abs=1e-4)
    assert summary['cost']['by_role']['pm'] == 3.0
    assert summary['cost']['per_merged_pr'] == summary['cost']['usd']
    assert summary['reliability']['counts']['tool_failures'] == 3
    assert summary['reliability']['per_100_sessions']['stop_failure'] == 33.3
    # 100 ticks: the 50th is in the first bucket, the 95th in the second
    assert summary['reliability']['tick'] == {'count': 100, 'p50': 0.014, 'p95': 0.041, 'failures': 3}
    assert [d['cost_usd'] for d in summary['per_day']] == [4.5, round(0.5 + backfill_cost(), 4)]


def test_no_name_path_or_secret_reaches_the_rollup_or_the_report():
    fixture()
    found = json.dumps(stats.report(30, now=NOW))
    rollup = (Path(stats._dir()) / 'daily.jsonl').read_text()
    for text in (found, rollup):
        for secret in SECRETS:
            assert secret not in text
    for row in stats.report(30, now=NOW)['days']:
        for item in row['counters'] + row['histograms']:
            assert all(re.fullmatch(r'[a-z0-9_-]+', str(v)) for v in item['fields'].values())


def test_every_rollup_row_passes_the_telemetry_catalog():
    """A name or enum value the rollup writes but the catalog doesn't declare could never be pushed."""
    fixture()
    for row in stats.report(30, now=NOW)['days']:
        assert telemetry_catalog.validate_row(row) == row


def test_a_closed_day_is_kept_and_today_is_computed_again(state):
    fixture()
    stats.report(2, now=NOW)
    sidecar = next(Path(history.archive_dir()).glob('alice-fix-login-*')) / stats.SIDECAR
    sidecar.write_text(json.dumps({'v': stats.V, 'days': {YESTERDAY: spent(99.0)}}))
    (Path(store.session_dir('bob-live')) / stats.SIDECAR).write_text(json.dumps({'v': stats.V, 'days': {TODAY: spent(2.0)}}))
    yesterday, today = stats.report(2, now=NOW)['days']
    assert counter(yesterday, 'agent.cost_usd', role='worker') == 1.5
    assert counter(today, 'agent.cost_usd', role='worker') == pytest.approx(2.0 + backfill_cost(), abs=1e-4)


def test_a_new_version_computes_closed_days_again(monkeypatch):
    fixture()
    stats.report(2, now=NOW)
    sidecar = next(Path(history.archive_dir()).glob('alice-fix-login-*')) / stats.SIDECAR
    monkeypatch.setattr(stats, 'V', stats.V + 1)
    sidecar.write_text(json.dumps({'v': stats.V, 'days': {YESTERDAY: spent(99.0)}}))
    yesterday, _ = stats.report(2, now=NOW)['days']
    assert counter(yesterday, 'agent.cost_usd', role='worker') == 99.0


def test_files_are_private():
    fixture()
    stats.report(2, now=NOW)
    live_folder = Path(store.session_dir('pm-live'))
    stats.record('pm-live', {'agent': 'claude', 'convs': {}}, 'local', now=NOW)
    assert stat.S_IMODE(os.stat(stats._dir()).st_mode) == 0o700
    for path in (Path(stats._dir()) / 'daily.jsonl', live_folder / stats.SIDECAR):
        assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_since_is_checked():
    for bad in (0, stats.MAX_SINCE + 1, 'x', None):
        with pytest.raises(ValueError):
            stats.report(bad, now=NOW)


def test_an_empty_install_reports_zeros():
    summary = stats.report(7, now=NOW)['summary']
    assert summary['sessions']['total'] == 0
    assert summary['cost']['per_merged_pr'] is None
    assert summary['reliability']['per_100_sessions']['stuck'] is None
    assert summary['reliability']['tick']['p50'] is None


# The sidecar.

def status(totals=None, model='claude-opus-5-5', failures=0, sid='c1', models=True):
    signals = {'session_id': sid, 'failures': {'count': failures}, 'subagents': {'done': 0, 'seconds': 0}}
    agent = {'agent': 'claude', 'session_id': sid, 'updated_at': 1, 'signals': signals}
    found = {'agents': [agent]}
    if totals is not None:
        full = {'input': 0, 'output': 0, 'read': 0, 'write_5m': 0, 'write_1h': 0, **totals}
        found['usage'] = {'model': model, 'totals': full}
        if models:
            found['usage']['models'] = {model: {'totals': full, 'cost': None}}
    return found


def sidecar(name):
    return json.loads((Path(store.session_dir(name)) / stats.SIDECAR).read_text())


def test_the_sidecar_counts_what_each_tick_added():
    live('one')
    stats.record('one', stats.observation(status({'input': 100, 'output': 10}, failures=1)), 'ssh', now=NOW)
    stats.record('one', stats.observation(status({'input': 150, 'output': 30}, failures=3)), 'ssh', now=NOW + 1)
    day = sidecar('one')['days'][TODAY]
    assert day['tokens']['opus-5-5'] == {'input': 150, 'output': 30, 'read': 0, 'write': 0}
    assert day['cost']['opus-5-5'] == pytest.approx((150 * 4 + 30 * 20) / 1e6)
    assert day['failures'] == 3
    assert sidecar('one')['env_type'] == 'ssh'


def test_a_conversation_that_starts_again_counts_in_full():
    live('one')
    stats.record('one', stats.observation(status({'input': 100})), 'local', now=NOW)
    stats.record('one', stats.observation(status({'input': 20})), 'local', now=NOW + 1)
    assert sidecar('one')['days'][TODAY]['tokens']['opus-5-5']['input'] == 120


def test_spend_after_midnight_goes_to_the_new_day():
    live('one')
    midnight = NOW + 12 * 3600
    stats.record('one', stats.observation(status({'input': 100})), 'local', now=midnight - 1)
    stats.record('one', stats.observation(status({'input': 130})), 'local', now=midnight + 1)
    days = sidecar('one')['days']
    assert days[TODAY]['tokens']['opus-5-5']['input'] == 100
    assert days['2026-12-25']['tokens']['opus-5-5']['input'] == 30


def test_an_older_helper_without_per_model_totals_counts_as_its_last_model():
    live('one')
    stats.record('one', stats.observation(status({'input': 100}, model='claude-sonnet-5', models=False)), 'ssh', now=NOW)
    assert sidecar('one')['days'][TODAY]['tokens']['sonnet-5']['input'] == 100


def test_a_session_without_agents_has_nothing_to_count():
    assert stats.observation({'agents': []}) is None
    assert stats.observation({'state': 'unavailable'}) is None


def test_an_unknown_env_type_is_not_copied():
    live('one')
    stats.record('one', stats.observation(status({'input': 1})), 'my-secret-host', now=NOW)
    assert sidecar('one')['env_type'] == 'other'


# The tick meter.

def test_the_tick_meter_flushes_to_perf_json():
    meter = stats.TickMeter()
    meter.observe(0.01, now=NOW)
    meter.observe(0.3, failed=True, now=NOW)
    assert meter.pending()[TODAY]['counts'][0] == 1
    assert stats.report(1, now=NOW, meter=meter)['summary']['reliability']['tick']['count'] == 2  # unflushed counts
    meter.flush()
    meter.observe(0.01, now=NOW)
    meter.flush()
    perf = json.loads((Path(stats._dir()) / 'perf.json').read_text())
    assert perf[TODAY]['counts'][0] == 2 and perf[TODAY]['failures'] == 1
    assert meter.pending() == {}


def test_a_failed_flush_keeps_the_counts(monkeypatch):
    meter = stats.TickMeter()
    meter.observe(0.01, now=NOW)

    def broken(*_):
        raise OSError('disk full')
    monkeypatch.setattr(stats, '_write', broken)
    with pytest.raises(OSError):
        meter.flush()
    assert meter.pending()[TODAY]['counts'][0] == 1


def test_percentile():
    assert stats.percentile((1, 2), [0, 0, 0], 0.5) is None
    assert stats.percentile((1, 2), [0, 2, 0], 0.5) == 1.5
    assert stats.percentile((1, 2), [0, 0, 5], 0.9) == 2  # the open top bucket gives its lower edge
