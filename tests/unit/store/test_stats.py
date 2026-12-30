"""The local stats: per-session sidecars, the tick meter, the daily rollup and its summary."""
import json
import os
import re
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox import hook_signals, usage  # noqa: E402
from devbox.store import devbox_store as store  # noqa: E402
from devbox.store import history  # noqa: E402
from devbox.store import stats  # noqa: E402
from devbox.store import telemetry_catalog, telemetry_scrub  # noqa: E402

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
    stats.reset_live()
    return tmp_path


def archived(name, ended_at, lifetime, kind='worker', resume=None, sidecar=None, events=(), meta=None, launch=None):
    folder = Path(history.archive_dir()) / ('%s-%d' % (name, int(ended_at * 1e9)))
    folder.mkdir(parents=True)
    (folder / 'meta.json').write_text(json.dumps({**store.META_DEFAULTS, **(meta or {})}))
    (folder / 'events.jsonl').write_text(''.join(json.dumps(e) + '\n' for e in events))
    if resume:
        (folder / 'resume.json').write_text(json.dumps(resume))
    if launch:
        (folder / 'launch.json').write_text(json.dumps(launch))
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


def test_an_ended_session_counts_the_family_it_ran_on_and_its_effort():
    yesterday = NOW - DAY
    archived('ran-opus', yesterday, 600, resume={'agent': 'claude', 'session_id': 'c1', 'model': 'haiku', 'effort': 'xhigh'},
             sidecar={'agent': 'claude', 'env_type': 'ssh', 'days': {YESTERDAY: spent(1.0, family='opus-5-5')}})
    archived('codex-run', yesterday, 600, resume={'agent': 'codex', 'session_id': 'c2', 'model': 'claude-haiku-4-5', 'effort': 'minimal'})
    archived('bare', yesterday, 600, resume={'agent': 'codex', 'session_id': 'c3', 'model': 'gpt-x', 'effort': 'turbo'})
    row = stats.report(2, now=NOW)['days'][0]
    sessions = sorted((c['fields']['agent'], c['fields']['family'], c['fields']['effort'])
                      for c in row['counters'] if c['name'] == 'agent.session')
    # Spend wins over the launch model; an effort or model the catalog doesn't know is default or other.
    assert sessions == [('claude', 'opus-5-5', 'xhigh'), ('codex', 'haiku-4-5', 'minimal'), ('codex', 'other', 'default')]
    assert telemetry_catalog.validate_row(row) == row


def ended_as(sidecar=None, **files):
    """(agent, family, effort) counted for one session that ended yesterday, None for a field it was counted without."""
    archived('one', NOW - DAY, 600, sidecar=sidecar, **files)
    row = stats.report(2, now=NOW)['days'][0]
    assert telemetry_catalog.validate_row(row) == row
    [session] = [c['fields'] for c in row['counters'] if c['name'] == 'agent.session']
    return tuple(session.get(k) for k in ('agent', 'family', 'effort'))


REMOTE = {'agent': 'claude', 'env_type': 'kubernetes'}  # a remote session's sidecar: its other records are on the target


def test_a_remote_session_with_tokens_counts_its_model_and_launch_effort():
    found = ended_as({**REMOTE, 'days': {YESTERDAY: spent(1.0, family='opus-5-6')}},
                     launch={'agent': 'claude', 'model': 'opus', 'effort': 'high'})
    assert found == ('claude', 'opus-5-6', 'high')


@pytest.mark.parametrize('model,family', [('opus', 'opus'), ('sonnet', 'sonnet'), ('haiku', 'haiku'), ('fable', 'fable'),
                                          ('claude-sonnet-5-6', 'sonnet-5-6'), ('claude-opus-9', 'opus'), ('', 'claude'),
                                          ('z-ai/glm-5', 'other')])
def test_a_remote_session_without_tokens_counts_its_launch_model(model, family):
    assert ended_as(REMOTE, launch={'agent': 'claude', 'model': model, 'effort': ''}) == ('claude', family, 'default')


def test_a_remote_session_from_before_launch_records_is_still_a_claude_session():
    assert ended_as(REMOTE) == ('claude', 'claude', 'default')


def test_a_codex_session_with_no_known_model_is_not_claude():
    assert ended_as(launch={'agent': 'codex', 'model': '', 'effort': 'low'}) == ('codex', 'other', 'low')


def test_a_session_with_no_agent_is_counted_under_no_model():
    assert ended_as() == ('unknown', None, None)
    summary = stats.report(2, now=NOW)['summary']['sessions']
    assert (summary['total'], summary['by_family_effort']) == (1, {})


def test_what_the_hooks_recorded_wins_field_by_field_over_the_launch_record():
    found = ended_as(resume={'agent': 'claude', 'session_id': 'c', 'model': 'claude-opus-5-6', 'effort': ''},
                     launch={'agent': 'claude', 'model': 'opus', 'effort': 'max'})
    assert found == ('claude', 'opus-5-6', 'max')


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


def test_long_haiku_prompts_are_priced_as_they_are_added():
    live('one')
    short, long = {'read': 90_000}, {'read': 290_000, 'long_read': 200_000}
    stats.record('one', stats.observation(status(short, model='claude-haiku-5-5')), 'ssh', now=NOW)
    stats.record('one', stats.observation(status(long, model='claude-haiku-5-5')), 'ssh', now=NOW + 1)
    day = sidecar('one')['days'][TODAY]
    assert day['tokens']['haiku-5-5'] == {'input': 0, 'output': 0, 'read': 290_000, 'write': 0}
    assert day['cost']['haiku-5-5'] == pytest.approx((90_000 * .01 + 200_000 * .05) / 1e6)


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


# Live counters and the caps.

def dropped(rows, reason):
    return sum(c['value'] for r in rows for c in r['counters'] if c['name'] == 'telemetry.dropped' and c['fields'] == {'reason': reason})


def test_a_live_count_lands_in_todays_row_and_passes_the_catalog():
    stats.count('error.status_tick', now=NOW)
    stats.count('agent.compact', 2, role='pm', now=NOW)
    stats.observe_value('perf.status_tick_seconds', 0.3, now=NOW)
    row = stats.report(1, now=NOW)['days'][0]
    assert {c['name']: c['value'] for c in row['counters']} == {'error.status_tick': 1, 'agent.compact': 2}
    assert [h['name'] for h in row['histograms']] == ['perf.status_tick_seconds']
    assert telemetry_catalog.validate_row(row) == row


def test_what_the_catalog_refuses_is_counted_as_dropped_and_never_raises():
    stats.count('ui.nonsense', feature='x', now=NOW)  # not declared
    stats.count('agent.compact', role='alice@example.com', now=NOW)
    stats.count('agent.compact', now=NOW)  # missing field
    stats.count('perf.status_tick_seconds', now=NOW)  # a histogram is not counted
    stats.observe_value('perf.status_tick_seconds', float('nan'), now=NOW)
    stats.count(['not', 'a', 'name'], now=NOW)
    rows = stats.report(1, now=NOW)['days']
    assert dropped(rows, 'unknown_event') == 3 and dropped(rows, 'bad_field') == 3
    assert telemetry_catalog.validate_row(rows[0]) == rows[0]


def test_count_does_no_file_io(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError('count() opened a file')
    monkeypatch.setattr('builtins.open', refuse)
    monkeypatch.setattr(os, 'makedirs', refuse)
    stats.count('error.status_tick', now=NOW)
    stats.observe_value('perf.status_tick_seconds', 0.3, now=NOW)
    stats.count('nonsense', now=NOW)


def test_live_counters_are_written_with_private_modes_and_read_back_after_a_restart(state):
    stats.count('error.status_tick', 3, now=NOW)
    stats.observe_value('perf.status_tick_seconds', 0.3, now=NOW)
    stats.flush_live()
    path = state / 'state' / 'stats' / 'live.json'
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    before = stats.report(1, now=NOW)['days'][0]
    stats.reset_live()
    stats.load_live()
    assert stats.report(1, now=NOW)['days'][0] == before


def test_a_closed_day_takes_its_live_counters_once_and_a_later_count_is_late(state):
    stats.count('error.status_tick', 2, now=NOW - DAY)
    stats.flush_live()
    today_row = stats.report(1, now=NOW)['days'][0]  # closes yesterday: folded, and gone from live
    assert today_row['counters'] == []
    stats.flush_live()
    assert json.loads((state / 'state' / 'stats' / 'live.json').read_text())['days'] == {}
    yesterday = stats.report(2, now=NOW)['days'][0]
    assert yesterday['closed'] and [(c['name'], c['value']) for c in yesterday['counters']] == [('error.status_tick', 2)]
    stats.count('error.status_tick', 5, now=NOW - DAY)  # arrives after the day closed
    rows = stats.report(2, now=NOW)['days']
    assert rows[0] == yesterday
    assert dropped(rows, 'late') == 1 and 'error.status_tick' not in [c['name'] for c in rows[1]['counters']]
    assert stats.report(2, now=NOW)['days'][1]['counters'] == rows[1]['counters']  # counted once, not again


def test_a_row_past_the_item_cap_is_cut_and_the_cut_counted(monkeypatch):
    monkeypatch.setattr(stats, 'MAX_ROW_ITEMS', 3)
    for family in ('opus', 'sonnet-4', 'haiku-4-5', 'other'):
        stats.count('agent.cost_usd', 1, family=family, role='pm', now=NOW)
    row = stats.report(1, now=NOW)['days'][0]
    assert len(row['counters']) == 3 and dropped([row], 'cap') == 2


def test_a_flood_stays_under_the_file_cap_and_drops_the_oldest_days_first(state, monkeypatch):
    monkeypatch.setattr(stats, 'MAX_ROWS_BYTES', 3000)
    rows = [{'day': '2026-06-%02d' % d, 'v': stats.V, 'closed': True, 'histograms': [],
             'counters': [{'name': 'agent.compact', 'fields': {'role': 'pm'}, 'value': d}] * 12} for d in range(1, 25)]
    path = state / 'state' / 'stats' / 'daily.jsonl'
    path.parent.mkdir(parents=True)
    path.write_text(''.join(stats._line(r) for r in rows))
    report = stats.report(1, now=NOW)
    kept = [json.loads(line)['day'] for line in path.read_text().splitlines()]
    assert path.stat().st_size <= 3000 + 400 and kept == sorted(kept) and kept[-1] == TODAY and '2026-06-01' not in kept
    assert dropped(stats.report(1, now=NOW)['days'], 'cap') >= 1 and report['days'][0]['day'] == TODAY


def histogram(row, name, **fields):
    found = [h['counts'] for h in row['histograms'] if h['name'] == name and fields.items() <= h['fields'].items()]
    return found[0] if found else None


def test_an_ended_session_counts_its_turns_once_over_all_its_days():
    yesterday = NOW - DAY
    days = {BEFORE: {'prompts': 4, 'answers': 4, 'idle_seconds': 100, 'waiting_seconds': 30},
            YESTERDAY: {'prompts': 3, 'answers': 2, 'idle_seconds': 500.5, 'waiting_seconds': 60}}
    archived('talker', yesterday, 600, resume={'agent': 'claude', 'session_id': 'c1'},
             sidecar={'agent': 'claude', 'env_type': 'local', 'turns': True, 'days': days})
    archived('old-hooks', yesterday, 600, resume={'agent': 'claude', 'session_id': 'c2'},
             sidecar={'agent': 'claude', 'env_type': 'local', 'days': {YESTERDAY: spent(1.0)}})
    rows = stats.report(3, now=NOW)['days']
    row = rows[1]
    assert rows[0]['histograms'] == [] and telemetry_catalog.validate_row(row) == row
    # 7 prompts, 6 answers, 600.5 s idle and 90 s waiting, each in its bucket; the session without turn counts adds nothing.
    assert histogram(row, 'agent.prompts', role='worker') == [0, 0, 0, 0, 1, 0, 0, 0, 0, 0]
    assert histogram(row, 'agent.answers', role='worker') == [0, 0, 0, 0, 1, 0, 0, 0, 0, 0]
    assert histogram(row, 'agent.idle_seconds', role='worker') == [0, 0, 1, 0, 0, 0, 0, 0, 0, 0]
    assert histogram(row, 'agent.waiting_seconds', role='worker') == [0, 1, 0, 0, 0, 0, 0, 0, 0, 0]


def test_the_sidecar_keeps_turn_totals_per_day():
    live('w')
    signals = {'session_id': 'c1', 'turns': {'prompts': 2, 'answers': 1, 'idle_seconds': 30, 'waiting_seconds': 5}}
    agent = {'agent': 'claude', 'updated_at': 1, 'signals': signals}
    stats.record('w', stats.observation({'agents': [agent]}), 'local', now=NOW - DAY)
    signals['turns'] = {'prompts': 5, 'answers': 4, 'idle_seconds': 90, 'waiting_seconds': 5}
    stats.record('w', stats.observation({'agents': [agent]}), 'local', now=NOW)
    car = json.loads((Path(store.session_dir('w')) / stats.SIDECAR).read_text())
    assert car['turns'] is True
    assert car['days'] == {YESTERDAY: {'prompts': 2, 'answers': 1, 'idle_seconds': 30, 'waiting_seconds': 5},
                           TODAY: {'prompts': 3, 'answers': 3, 'idle_seconds': 60}}


# Failures by cause.

def observed(**failures):
    signals = {'session_id': 'c1', 'failures': failures}
    return stats.observation({'agents': [{'agent': 'claude', 'signals': signals}]})


def reliability():
    return stats.report(1, now=NOW)['summary']['reliability']


@pytest.mark.parametrize('error', stats.API_ERRORS + ('a_new_error', None))
def test_a_stop_failure_is_counted_by_api_error_type(error):
    live('solo')
    (Path(store.session_dir('solo')) / 'events.jsonl').write_text(json.dumps({'at': NOW, 'type': 'stop_failure', 'error': error}) + '\n')
    found = reliability()
    assert found['stop_failures'] == {error if error in stats.API_ERRORS else 'other': 1}
    assert found['counts']['stop_failure'] == 1
    row = stats.report(1, now=NOW)['days'][0]
    assert telemetry_catalog.validate_row(row) == row


def test_tool_failures_are_broken_down_by_tool_and_cause():
    live('solo')
    stats.record('solo', observed(count=3, by={'bash/exit_nonzero': 2, 'read/not_found': 1}), 'ssh', now=NOW)
    stats.record('solo', observed(count=4, by={'bash/exit_nonzero': 3, 'read/not_found': 1}), 'ssh', now=NOW)
    found = reliability()
    assert found['tool_failures'] == {'by_tool': {'bash': 3, 'read': 1}, 'by_cause': {'exit_nonzero': 3, 'not_found': 1}}
    assert found['counts']['tool_failures'] == 4
    row = stats.report(1, now=NOW)['days'][0]
    assert telemetry_catalog.validate_row(row) == row


def test_an_older_helpers_failures_count_as_other():
    live('solo')
    stats.record('solo', observed(count=2), 'ssh', now=NOW)
    found = reliability()
    assert found['tool_failures'] == {'by_tool': {'other': 2}, 'by_cause': {'other': 2}}


def test_a_helper_updated_mid_conversation_classifies_only_the_new_failures():
    live('solo')
    stats.record('solo', observed(count=2), 'ssh', now=NOW)
    stats.record('solo', observed(count=3, by={'bash/timeout': 1}), 'ssh', now=NOW)
    assert reliability()['tool_failures']['by_cause'] == {'timeout': 1, 'other': 2}


def test_a_new_conversation_under_the_same_id_counts_all_its_failures():
    live('solo')
    stats.record('solo', observed(count=5, by={'bash/timeout': 5}), 'ssh', now=NOW)
    stats.record('solo', observed(count=2, by={'bash/timeout': 2}), 'ssh', now=NOW)
    assert reliability()['tool_failures']['by_tool'] == {'bash': 7}


def test_unknown_tools_and_causes_from_a_helper_are_never_stored():
    folder = live('solo')
    stats.record('solo', observed(count=3, by={'acme_secret_tool/exit_nonzero': 1, 'bash//home/alice': 1, 'junk': 1}), 'ssh', now=NOW)
    assert reliability()['tool_failures'] == {'by_tool': {'other': 2, 'bash': 1},
                                              'by_cause': {'exit_nonzero': 1, 'other': 2}}
    stored = (folder / stats.SIDECAR).read_text() + (Path(stats._dir()) / 'daily.jsonl').read_text()
    assert 'acme' not in stored and 'alice' not in stored


def test_totals_equal_the_breakdown_over_rows_kept_from_before_it():
    fixture()
    found = stats.report(30, now=NOW)['summary']['reliability']
    total = found['counts']['tool_failures']
    assert sum(found['tool_failures']['by_tool'].values()) == total == sum(found['tool_failures']['by_cause'].values())
    assert sum(found['stop_failures'].values()) == found['counts']['stop_failure']


# Refused calls.

def refused(**refusals):
    signals = {'session_id': 'c1', 'refusals': refusals}
    return stats.observation({'agents': [{'agent': 'claude', 'signals': signals}]})


def test_refused_calls_are_counted_by_tool_and_not_as_failures():
    live('solo')
    stats.record('solo', refused(count=2, by={'bash': 2}), 'ssh', now=NOW)
    stats.record('solo', refused(count=4, by={'bash': 3, 'read': 1}), 'ssh', now=NOW)
    found = reliability()
    assert found['counts']['tool_refusals'] == 4 and found['tool_refusals'] == {'by_tool': {'bash': 3, 'read': 1}}
    assert found['counts']['tool_failures'] == 0
    row = stats.report(1, now=NOW)['days'][0]
    assert telemetry_catalog.validate_row(row) == row


def test_a_new_conversation_under_the_same_id_counts_all_its_refusals():
    live('solo')
    stats.record('solo', refused(count=5, by={'bash': 5}), 'ssh', now=NOW)
    stats.record('solo', refused(count=2, by={'bash': 2}), 'ssh', now=NOW)
    assert reliability()['counts']['tool_refusals'] == 7


def test_unknown_tool_names_in_a_helpers_refusals_are_never_stored():
    folder = live('solo')
    stats.record('solo', refused(count=2, by={'acme_secret_tool': 1, '/home/alice': 1}), 'ssh', now=NOW)
    assert reliability()['tool_refusals'] == {'by_tool': {'other': 2}}
    stored = (folder / stats.SIDECAR).read_text() + (Path(stats._dir()) / 'daily.jsonl').read_text()
    assert 'acme' not in stored and 'alice' not in stored


def test_exceptions_are_listed_by_source_and_type():
    for frame in ('00000001', '00000002'):
        stats.count_exception_fields({'source': 'hub', 'exc_type': 'keyerror', 'frame': frame}, now=NOW)
    stats.count_exception_fields({'source': 'web', 'exc_type': 'other', 'frame': '00000003'}, now=NOW)
    assert reliability()['exceptions'] == {'hub': {'keyerror': 2}, 'web': {'other': 1}}


def test_the_failure_lists_match_the_catalog():
    assert telemetry_catalog.FAILED_TOOLS == hook_signals.TOOLS
    assert telemetry_catalog.FAILURE_CAUSES == hook_signals.CAUSES
    assert telemetry_catalog.API_ERRORS == stats.API_ERRORS + ('other',)


def spool_skills(*names):
    stats.count_spooled([{'n': 'agent.skill', 'f': {'skill': n}, 'v': 1} for n in names],
                        {'role': 'worker', 'family': 'opus'})


def counted_skills():
    return stats.report(since=1)['summary']['skills']


def test_a_private_skill_shows_by_name_on_this_install():
    spool_skills('acme:secret-sauce', 'acme:secret-sauce', 'devbox:devbox-msg', '<b>bad</b>')
    assert counted_skills() == {'acme.secret-sauce': 2, 'devbox-msg': 1, 'other': 1}


def test_a_day_holds_a_limited_number_of_private_skills():
    names = ['mine-%d' % i for i in range(stats.MAX_PRIVATE_SKILLS + 3)]
    spool_skills(*names, names[0], 'devbox-msg')
    found = counted_skills()
    assert found['other'] == 3 and found[names[0]] == 2 and found['devbox-msg'] == 1
    assert len(found) == stats.MAX_PRIVATE_SKILLS + 2


def test_a_spooled_skill_with_a_bad_field_is_dropped():
    stats.count_spooled([{'n': 'agent.skill', 'f': {'skill': 'mine', 'family': 'nope', 'role': 'worker'}, 'v': 1}])
    assert counted_skills() == {}


def test_only_the_spool_may_count_a_private_skill():
    stats.count('agent.skill', skill='mine', family='opus', role='worker')
    assert counted_skills() == {}


# Provider models: named in this install's own numbers, never in what leaves it.

PRICE = {'input': 1.0, 'output': 4.0, 'read': 0.1, 'write_5m': 1.0, 'write_1h': 1.0}
MILLION = {'input': 1_000_000, 'output': 1_000_000, 'read': 0, 'write_5m': 0, 'write_1h': 0}


def provider_status(models, billing='per_token', agent='claude', provider=True, sid='c1'):
    """A session's status with the usage MODELS ({model: price or None}), each having spent a million in and out."""
    usage_models = {m: {'totals': dict(MILLION), 'cost': None, 'price': price} for m, price in models.items()}
    found = {'agents': [{'agent': agent, 'session_id': sid, 'updated_at': 1}], 'usage': {'models': usage_models}}
    if provider:
        found['provider'] = {'id': 'acme', 'billing': billing}
    return found


def recorded(name, status, now=NOW):
    if not os.path.isdir(store.session_dir(name)):
        live(name)
    stats.record(name, stats.observation(status), 'local', now=now)


def test_provider_models_are_listed_by_id_with_their_own_cost():
    recorded('a', provider_status({'z-ai/glm-5.3': PRICE, 'anthropic/claude-sonnet-4': {**PRICE, 'output': 2.0}}))
    cost = stats.report(1, now=NOW)['summary']['cost']
    assert cost['by_family'] == {'z-ai/glm-5.3': 5.0, 'anthropic/claude-sonnet-4': 3.0}
    assert cost['tokens']['z-ai/glm-5.3']['input'] == 1_000_000
    assert cost['by_family_role']['z-ai/glm-5.3'] == {'worker': 5.0}
    assert (cost['usd'], cost['unpriced']) == (8.0, {})


def test_claude_models_on_the_plan_stay_grouped_by_family():
    recorded('a', status(totals=MILLION))
    assert list(stats.report(1, now=NOW)['summary']['cost']['tokens']) == ['opus-5-5']


@pytest.mark.parametrize('billing,why', [('per_token', 'unknown'), ('subscription', 'none'), ('none', 'none')])
def test_a_model_without_a_price_has_tokens_and_no_cost(billing, why):
    recorded('a', provider_status({'qwen3:32b': None}, billing=billing))
    cost = stats.report(1, now=NOW)['summary']['cost']
    assert cost['tokens']['qwen3:32b']['output'] == 1_000_000
    assert cost['by_family'] == {} and cost['usd'] == 0
    assert cost['unpriced'] == {'qwen3:32b': why}


def test_codex_on_its_plan_names_the_model_with_no_cost():
    recorded('a', provider_status({'gpt-5.5': None}, agent='codex', provider=False))
    assert stats.report(1, now=NOW)['summary']['cost']['unpriced'] == {'gpt-5.5': 'none'}


def test_a_price_read_late_still_prices_the_tokens_already_counted():
    recorded('a', provider_status({'z-ai/glm-5.3': None}))
    recorded('a', provider_status({'z-ai/glm-5.3': PRICE}))
    cost = stats.report(1, now=NOW)['summary']['cost']
    assert cost['by_family'] == {'z-ai/glm-5.3': 5.0} and cost['unpriced'] == {}
    assert cost['tokens']['z-ai/glm-5.3']['input'] == 1_000_000


def test_only_so_many_model_names_are_kept_and_the_rest_count_as_other(monkeypatch):
    monkeypatch.setattr(stats, 'MAX_MODELS', 2)
    recorded('a', provider_status({'m1': PRICE, 'm2': PRICE}))
    recorded('b', provider_status({'m3': PRICE, 'm4': PRICE}))
    cost = stats.report(1, now=NOW)['summary']['cost']
    assert len([label for label in cost['tokens'] if label != 'other']) == 2
    assert cost['tokens']['other']['input'] == 2_000_000 and cost['usd'] == 20.0


@pytest.mark.parametrize('model', ['has space', 'x' * 101, '<b>'])
def test_what_does_not_look_like_a_model_id_is_other(model):
    recorded('a', provider_status({model: PRICE}))
    assert list(stats.report(1, now=NOW)['summary']['cost']['tokens']) == ['other']


def test_an_old_sidecar_without_model_names_stays_other():
    live('a', sidecar={'agent': 'claude', 'env_type': 'local', 'days': {TODAY: spent(0.5, family='other')}})
    assert list(stats.report(1, now=NOW)['summary']['cost']['tokens']) == ['other']


def test_the_row_that_leaves_holds_no_model_id():
    recorded('a', provider_status({'acme/private-deploy': PRICE, 'qwen3:32b': None, 'anthropic/claude-sonnet-4': PRICE}))
    row = stats.report(1, now=NOW)['days'][0]
    sent = telemetry_scrub.public_row(row)
    assert telemetry_catalog.validate_row(sent)
    text = json.dumps(sent)
    assert 'private-deploy' not in text and 'qwen3' not in text and 'anthropic' not in text
    assert counter(sent, 'agent.tokens', family='other', kind='input') == 2_000_000
    assert len([c for c in sent['counters'] if c['name'] == 'agent.tokens' and c['fields']['family'] == 'other']) == 2
    assert counter(sent, 'agent.cost_usd', family='sonnet-4') == 5.0
    with pytest.raises(Exception):
        telemetry_catalog.validate_row(row)


def pi_status(costs, sid='p1', tokens=None):
    full = dict.fromkeys(('input', 'output', 'read', 'write_5m', 'write_1h'), 0)
    full.update(tokens or {'input': 100, 'output': 10})
    models = {model: {'totals': dict(full), 'cost': cost} for model, cost in costs.items()}
    return {'agents': [{'agent': 'pi', 'session_id': sid, 'updated_at': 1}],
            'usage': {'agent': 'pi', 'model': next(iter(costs)), 'models': models, 'totals': dict(full)}}


def test_pi_observation_records_its_own_costs_and_billing_kind():
    obs = stats.observation(pi_status({'openrouter/model-a': 0.25}))
    assert obs['agent'] == 'pi'
    conv = obs['convs']['p1']
    assert conv['billing'] == 'recorded' and conv['costs'] == {'openrouter/model-a': 0.25}
    assert conv['models']['openrouter/model-a']['input'] == 100


def test_pi_recorded_cost_is_deltaed_and_resets_when_a_transcript_restarts():
    recorded('pi', pi_status({'openrouter/model-a': 0.10}, tokens={'input': 100, 'output': 10}))
    recorded('pi', pi_status({'openrouter/model-a': 0.25}, tokens={'input': 300, 'output': 30}), now=NOW + 1)
    day = sidecar('pi')['days'][TODAY]
    assert day['cost']['other'] == pytest.approx(0.25)
    assert day['tokens']['other']['input'] == 300 and day['tokens']['other']['write'] == 0
    recorded('pi', pi_status({'openrouter/model-a': 0.05}, tokens={'input': 20, 'output': 2}), now=NOW + 2)
    day = sidecar('pi')['days'][TODAY]
    assert day['cost']['other'] == pytest.approx(0.30)
    assert day['tokens']['other']['input'] == 320 and day['tokens']['other']['output'] == 32
    assert sidecar('pi')['convs']['p1']['costs'] == {'openrouter/model-a': 0.05}


def test_pi_zero_recorded_cost_is_none_and_missing_cost_is_unpriced():
    recorded('free', pi_status({'openrouter/free': 0.0}))
    cost = stats.report(1, now=NOW)['summary']['cost']
    assert cost['usd'] == 0 and cost['by_family'] == {}
    assert cost['unpriced'] == {'openrouter/free': 'none'}
    assert cost['tokens']['openrouter/free']['input'] == 100

    recorded('unknown', pi_status({'openrouter/mystery': None}))
    cost = stats.report(1, now=NOW)['summary']['cost']
    assert cost['usd'] == 0 and cost['unpriced'] == {'openrouter/free': 'none', 'openrouter/mystery': 'unknown'}
    assert cost['tokens']['openrouter/mystery']['output'] == 10


def test_a_pi_session_counts_under_its_agent_effort_and_provider_kind():
    launch = {'agent': 'pi', 'model': 'openrouter/model-a', 'effort': 'off', 'provider_kind': 'openrouter'}
    tokens = {'input': 100, 'output': 10, 'read': 0, 'write': 0}
    sidecar = {'agent': 'pi', 'env_type': 'local', 'days': {YESTERDAY: {
        'tokens': {'other': tokens},
        'cost': {'other': 1.25},
        'models': {'openrouter/model-a': {'family': 'other', 'tokens': tokens, 'cost': 1.25}}}}}
    archived('pi-session', NOW - DAY, 600, resume={'agent': 'pi', 'session_id': 'p9', 'model': 'openrouter/model-a'},
             launch=launch, sidecar=sidecar)
    found = stats.report(2, now=NOW)
    row = found['days'][0]
    assert counter(row, 'agent.session', role='worker', agent='pi', env_type='local', family='other',
                   effort='off', provider='openrouter') == 1
    assert counter(row, 'agent.cost_usd', family='other', role='worker', provider='openrouter') == 1.25
    assert counter(row, 'agent.tokens', family='other', role='worker', kind='input', provider='openrouter') == 100
    assert found['summary']['sessions']['by_agent'] == {'pi': 1}
    sent = telemetry_scrub.public_row(row)
    assert telemetry_catalog.validate_row(sent) == sent
    assert 'openrouter/model-a' not in json.dumps(sent)
    assert counter(sent, 'agent.session', agent='pi', provider='openrouter') == 1
    assert counter(sent, 'agent.cost_usd', family='other', provider='openrouter') == 1.25
