"""A failure the remote helper catches and answers as an error is counted as error.exception{source: helper},
with the exception's type and code location and nothing of its message."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.remote import remote  # noqa: E402
from devbox.store import counter_spool  # noqa: E402
from devbox.store import devbox_store as store  # noqa: E402
from devbox.store import telemetry_catalog as catalog  # noqa: E402

FAKE_TOKEN = 'ghp_' + 'SECRETTOKEN123'  # built here so no secret-shaped literal sits in the source
LEAKS = (FAKE_TOKEN, '/home/alice')


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    Path(store.session_dir('w')).mkdir(parents=True)
    monkeypatch.setattr(remote, '_helper_spool', [])


def boom(request):
    raise ValueError('token %s at /home/alice/key' % FAKE_TOKEN)


def test_a_session_call_failure_returns_in_its_snapshot_with_no_message(monkeypatch):
    with monkeypatch.context() as patched:
        patched.setattr(remote, 'rpc', boom)
        reply = remote._answer(json.dumps({'operation': 'spawn', 'session': 'w'}))
    assert 'error' in reply
    snapshot = remote.snapshot(['w'], {})
    (record,) = snapshot['states']['w']['telemetry']
    assert record['n'] == 'error.exception'
    assert record['f']['source'] == 'helper' and record['f']['exc_type'] == 'valueerror'
    assert catalog.validate('error.exception', record['f'])
    assert not any(leak in json.dumps(snapshot) for leak in LEAKS)
    assert 'telemetry' not in snapshot


def test_a_call_with_no_session_returns_in_the_next_snapshot_once():
    remote._answer('not json')
    first = remote.snapshot([], {})
    (record,) = first['telemetry']
    assert record['f']['source'] == 'helper'
    assert 'telemetry' not in remote.snapshot([], {})


def test_the_helper_spool_is_capped():
    for _ in range(counter_spool.MAX_TAKEN + 10):
        remote._answer('not json')
    assert len(remote.snapshot([], {})['telemetry']) == counter_spool.MAX_TAKEN


def test_a_clean_call_counts_nothing():
    remote._answer(json.dumps({'operation': 'snapshot', 'sessions': ['w']}))
    assert 'telemetry' not in remote.snapshot(['w'], {})['states']['w']
