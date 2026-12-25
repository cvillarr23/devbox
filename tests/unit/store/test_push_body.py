"""The push body: which days the next push carries, its exact bytes, and what it must never hold."""
import datetime
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.store import devbox_store as store  # noqa: E402
from devbox.store import push_body, stats, telemetry_catalog  # noqa: E402

NOW = datetime.datetime(2026, 12, 25, 12, tzinfo=datetime.timezone.utc).timestamp()
TOKEN = 'dbxp_SECRETTOKENVALUE'


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    (tmp_path / 'state' / 'sessions').mkdir(parents=True)
    stats.reset_live()
    return tmp_path


def day_ago(n):
    return datetime.datetime.fromtimestamp(NOW - n * 86400, datetime.timezone.utc).strftime('%Y-%m-%d')


def row(day, **extra):
    counters = [{'name': 'telemetry.dropped', 'fields': {'reason': 'cap'}, 'value': 1}]
    return {'day': day, 'v': stats.V, 'closed': True, 'counters': counters, 'histograms': [], **extra}


def seed(rows):
    path = Path(store.state_dir()) / stats.DIR
    path.mkdir(parents=True, exist_ok=True)
    (path / 'daily.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
    return path


def test_the_body_is_schema_install_and_rows_oldest_first_then_today():
    seed([row(day_ago(2)), row(day_ago(1))])
    body = push_body.next_push(now=NOW)
    assert body['schema'] == telemetry_catalog.SCHEMA
    assert set(body['install']) == {'devbox_version', 'deploy', 'platform', 'arch', 'env_types'}
    assert [r['day'] for r in body['rows']] == [day_ago(2), day_ago(1), day_ago(0)]
    assert body['rows'][-1]['closed'] is False


def test_sent_days_are_left_out_and_push_json_is_not_written():
    path = seed([row(day_ago(2)), row(day_ago(1))])
    (path / 'push.json').write_text(json.dumps({'sent_days': [day_ago(2)]}))
    before = (path / 'push.json').read_text()
    assert [r['day'] for r in push_body.next_push(now=NOW)['rows']] == [day_ago(1), day_ago(0)]
    assert (path / 'push.json').read_text() == before


def test_a_missing_or_bad_push_json_means_nothing_sent():
    path = seed([row(day_ago(1))])
    assert day_ago(1) in [r['day'] for r in push_body.next_push(now=NOW)['rows']]
    (path / 'push.json').write_text('not json')
    assert day_ago(1) in [r['day'] for r in push_body.next_push(now=NOW)['rows']]


def test_more_than_the_limit_keeps_the_newest_days_and_today():
    seed([row(day_ago(n)) for n in range(1, 21)])
    days = [r['day'] for r in push_body.next_push(now=NOW)['rows']]
    assert len(days) == 14 and days[-1] == day_ago(0) and days[0] == day_ago(13) and days == sorted(days)
    assert len(push_body.next_push(now=NOW, max_rows=3)['rows']) == 3


def test_encode_is_deterministic_compact_and_equal_to_the_pretty_form():
    seed([row(day_ago(1))])
    body = push_body.next_push(now=NOW)
    raw = push_body.encode(body)
    assert raw == push_body.encode(push_body.next_push(now=NOW))
    assert b', ' not in raw and b': ' not in raw
    assert json.loads(raw) == json.loads(push_body.pretty(body)) == body


def test_a_planted_path_or_token_is_withheld_without_holding_back_the_other_days():
    bad = row(day_ago(2))
    bad['counters'][0]['fields']['reason'] = '/home/alice/' + TOKEN
    seed([bad, row(day_ago(1))])
    body = push_body.next_push(now=NOW)
    assert [r['day'] for r in body['rows'] if r['closed']] == [day_ago(1)]
    assert body['withheld'] == [{'day': day_ago(2), 'reason': 'catalog'}]
    assert TOKEN not in push_body.pretty(body) and b'withheld' not in push_body.encode(body)


def test_a_row_the_scrubber_refuses_is_withheld(monkeypatch):
    seed([row(day_ago(1))])
    monkeypatch.setattr(push_body.telemetry_scrub, 'scan', lambda obj: 'secret')
    body = push_body.next_push(now=NOW)
    assert body['rows'] == [] and {w['reason'] for w in body['withheld']} == {'secret'}


def test_a_bad_install_still_fails(monkeypatch):
    monkeypatch.setattr(push_body.release, 'version', lambda: 'unknown')
    with pytest.raises(telemetry_catalog.CatalogError):
        push_body.next_push(now=NOW)


def test_the_push_token_is_in_no_output():
    path = seed([row(day_ago(1))])
    (path / 'push-token').write_text(TOKEN)
    assert TOKEN not in push_body.pretty(push_body.next_push(now=NOW))
    assert TOKEN.encode() not in push_body.encode(push_body.export_body(now=NOW))


def test_export_holds_every_kept_row_even_sent_ones():
    path = seed([row(day_ago(n)) for n in range(1, 21)])
    (path / 'push.json').write_text(json.dumps({'sent_days': [day_ago(1)]}))
    days = [r['day'] for r in push_body.export_body(now=NOW)['rows']]
    assert day_ago(1) in days and len(days) == 21


def test_todays_row_holds_a_counter_that_is_not_flushed_yet():
    stats.count('telemetry.dropped', now=NOW, reason='cap')
    today = push_body.next_push(now=NOW)['rows'][-1]
    assert today['day'] == day_ago(0) and today['closed'] is False
    assert {'name': 'telemetry.dropped', 'fields': {'reason': 'cap'}, 'value': 1} in today['counters']


def test_todays_row_holds_a_status_tick_the_meter_has_not_flushed():
    meter = stats.TickMeter()
    meter.observe(0.01, now=NOW)
    assert not any(h['name'] == 'perf.status_tick_seconds' for h in push_body.next_push(now=NOW)['rows'][-1]['histograms'])
    today = push_body.next_push(now=NOW, meter=meter)['rows'][-1]
    assert [sum(h['counts']) for h in today['histograms'] if h['name'] == 'perf.status_tick_seconds'] == [1]
