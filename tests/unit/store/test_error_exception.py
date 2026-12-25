"""error.exception and error.crash: what is counted when code fails, and that none of the failure's text rides along."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.store import counter_spool, stats  # noqa: E402
from devbox.store import devbox_store as store  # noqa: E402
from devbox.store import telemetry_catalog as catalog  # noqa: E402
from devbox.store import telemetry_scrub as scrub  # noqa: E402

NOW = 1_798_113_600  # 2026-12-24 12:00 UTC
TODAY = '2026-12-24'
FAKE_KEY = 'sk-ant-' + 'api03-' + 'SECRET'  # built here so no secret-shaped literal sits in the source
LEAKS = ('hunter2', 'alice@example.com', '/home/alice', FAKE_KEY)


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    Path(store.session_dir('w')).mkdir(parents=True)
    stats.reset_live()


def raised_from_a_home_file(tmp_path, exc_class=ValueError):
    source = tmp_path / 'home' / 'alice' / 'boom.py'
    source.parent.mkdir(parents=True)
    source.write_text('def go(token="%s", email="alice@example.com"):\n' % FAKE_KEY +
                      '    raise EXC("hunter2 alice@example.com /home/alice")\n')
    namespace = {'EXC': exc_class}
    exec(compile(source.read_text(), str(source), 'exec'), namespace)
    with pytest.raises(exc_class) as caught:
        namespace['go']()
    return caught.value


def live_exceptions():
    return {key: n for day in stats._live.values() for key, n in day['c'].items() if key[0] == 'error.exception'}


def test_an_event_holds_none_of_the_message_locals_or_path(tmp_path):
    stats.count_exception('gateway', raised_from_a_home_file(tmp_path), now=NOW)
    (((name, fields), value),) = live_exceptions().items()
    assert dict(fields) == {'exc_type': 'valueerror', 'frame': scrub.frames(None).hash, 'source': 'gateway'}
    assert value == 1
    assert scrub.scan(dict(fields)) is None
    assert not any(leak in repr(live_exceptions()) for leak in LEAKS)


def test_a_third_party_type_reports_as_its_builtin_base():
    aiohttp = pytest.importorskip('aiohttp')
    exc = aiohttp.ClientConnectorError(aiohttp.client_reqrep.ConnectionKey('h', 1, False, None, None, None, None),
                                       OSError('refused at /home/alice'))
    assert scrub.exception_fields('hub', exc)['exc_type'] in ('oserror', 'connectionerror')

    class OurError(Exception):
        pass
    assert scrub.exception_fields('hub', OurError('x'))['exc_type'] == 'exception'
    assert scrub.exception_fields('hub', Warning('x'))['exc_type'] == 'other'  # a built-in outside the catalog


def test_the_frame_is_the_innermost_devbox_function():
    with pytest.raises(catalog.CatalogError) as caught:
        catalog.validate('nope', {})
    fields = scrub.exception_fields('hub', caught.value)
    assert fields['frame'] == scrub.frames(caught.value.__traceback__).hash
    assert fields['frame'] != scrub.frames(None).hash


def test_a_day_holds_at_most_fifty_distinct_fingerprints():
    for i in range(stats.MAX_EXCEPTIONS + 5):
        stats.count_exception_fields({'source': 'web', 'exc_type': 'other', 'frame': '%08x' % i}, now=NOW)
    stats.count_exception_fields({'source': 'web', 'exc_type': 'other', 'frame': '%08x' % 0}, now=NOW)
    held = live_exceptions()
    assert len(held) == stats.MAX_EXCEPTIONS
    assert held[('error.exception', (('exc_type', 'other'), ('frame', '00000000'), ('source', 'web')))] == 2
    assert stats._live[TODAY]['c'][('telemetry.dropped', (('reason', 'cap'),))] == 5


def test_a_bad_event_is_dropped_not_raised():
    stats.count_exception_fields({'source': 'web', 'exc_type': 'a message with spaces', 'frame': 'zz'}, now=NOW)
    assert live_exceptions() == {}


def test_a_crash_marker_is_counted_once_on_the_next_start():
    stats.count_previous_crash()
    assert 'error.crash' not in repr(stats._live)  # a clean run left no marker
    stats.mark_crash()
    marker = Path(stats._dir()) / stats.CRASH_FILE
    assert marker.exists() and marker.read_text() == ''
    stats.count_previous_crash()
    stats.count_previous_crash()
    assert not marker.exists()
    (counted,) = [n for key, n in stats._live[stats._day()]['c'].items() if key[0] == 'error.crash']
    assert counted == 1
    assert marker.parent.name == 'stats'


def test_a_swallowed_hook_exception_is_spooled_as_type_and_frame_only(tmp_path):
    counter_spool.append_exception('w', 'hook', raised_from_a_home_file(tmp_path, KeyError))
    spooled = counter_spool.take('w')
    assert spooled[0]['n'] == 'error.exception'
    assert spooled[0]['f']['exc_type'] == 'keyerror'
    assert not any(leak in json.dumps(spooled) for leak in LEAKS)
    stats.count_spooled(spooled)
    assert len(live_exceptions()) == 1
