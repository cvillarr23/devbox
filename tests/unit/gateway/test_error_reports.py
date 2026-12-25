"""The gateway counts what it fails on, by type and place only, and leaves a marker when it dies."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.gateway import server
from devbox.store import stats


def held(name):
    return {key: n for day in stats._live.values() for key, n in day['c'].items() if key[0] == name}


@pytest.fixture(autouse=True)
def fresh_counters():
    stats.reset_live()


@pytest.mark.asyncio
async def test_an_unhandled_exception_is_counted_by_type_and_still_answers_500(dashboard, monkeypatch):
    client, _ = dashboard

    async def broken(rt):
        raise ZeroDivisionError('token=hunter2 for alice@example.com in /home/alice')
    monkeypatch.setattr(server, '_doctor_data', broken)
    assert (await client.get('/api/doctor')).status == 500
    ((key, count),) = held('error.exception').items()
    assert dict(key[1])['source'] == 'gateway' and dict(key[1])['exc_type'] == 'zerodivisionerror'
    assert count == 1
    assert 'hunter2' not in repr(held('error.exception'))


@pytest.mark.asyncio
async def test_a_mapped_error_is_not_an_exception_report(dashboard, monkeypatch):
    client, _ = dashboard

    async def refused(rt):
        raise ValueError('bad input')
    monkeypatch.setattr(server, '_doctor_data', refused)
    assert (await client.get('/api/doctor')).status == 400
    assert held('error.exception') == {}


@pytest.mark.asyncio
async def test_the_dashboard_reports_errors_as_web_whatever_source_it_claims(dashboard):
    client, _ = dashboard
    events = [{'name': 'error.exception', 'fields': {'source': 'gateway', 'exc_type': 'typeerror', 'frame': 'deadbeef'}},
              {'name': 'error.exception', 'fields': {'exc_type': 'a message', 'frame': 'deadbeef'}}]
    response = await client.post('/api/telemetry/ui', json={'events': events},
                                 headers={'Origin': str(client.make_url('/'))[:-1]})
    assert response.status == 200
    ((key, _),) = held('error.exception').items()
    assert dict(key[1]) == {'source': 'web', 'exc_type': 'typeerror', 'frame': 'deadbeef'}


def test_a_failing_run_leaves_the_crash_marker_and_a_clean_exit_does_not(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    (tmp_path / 'state').mkdir()
    marker = Path(stats._dir()) / stats.CRASH_FILE

    async def clean():
        return None
    monkeypatch.setattr(server, 'main', clean)
    server.run()
    assert not marker.exists()

    async def dies():
        raise OSError('port in use at /home/alice')
    monkeypatch.setattr(server, 'main', dies)
    with pytest.raises(OSError):
        server.run()
    assert marker.exists() and marker.read_text() == ''


def test_the_count_of_a_fatal_exit_reaches_the_live_file(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    (tmp_path / 'state').mkdir()

    async def dies():
        raise OSError('port in use')
    monkeypatch.setattr(server, 'main', dies)
    with pytest.raises(OSError):
        server.run()
    stats.reset_live()
    stats.load_live()
    assert held('error.exception')
