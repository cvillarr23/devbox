"""The harness registry and the normalized lifecycle event behind managed Pi sessions."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.agents import harnesses, lifecycle  # noqa: E402
from devbox import redact  # noqa: E402


def test_claude_is_the_default_and_pi_describes_its_own_controls():
    assert harnesses.DEFAULT == 'claude'
    assert harnesses.AGENTS == ('claude', 'codex', 'pi')
    assert harnesses.get('claude')['default'] is True
    assert harnesses.exists('pi') and not harnesses.exists('aider')
    assert harnesses.label('pi') == 'Pi' and harnesses.label('other') == 'other'
    pi = harnesses.get('pi')
    assert pi['lifecycle'] == 'extension' and pi['delivery'] == 'boundary'
    assert pi['provider_source'] == 'login' and pi['login_provider'] == 'pi'
    assert pi['provider_in_request'] is False and pi['permission_modes'] == ()
    assert 'off' in pi['efforts'] and pi['effort_always'] is True
    assert harnesses.effort_levels('pi') == pi['efforts'] and harnesses.permission_modes('codex') == ()
    assert harnesses.effort_levels('unknown') == () and harnesses.permission_modes('unknown') == ()


def test_public_descriptions_are_copies_for_the_dashboard():
    rows = harnesses.public()
    assert [row['id'] for row in rows] == list(harnesses.AGENTS)
    assert all(row['available'] is True and row['problem'] == '' for row in rows)
    pi = next(row for row in rows if row['id'] == 'pi')
    assert pi['efforts'][0] == 'off' and pi['permission_modes'] == [] and pi['plan_models'] == []
    assert 'provider_kinds' not in pi and 'executable' not in pi
    rows[0]['efforts'].append('changed')
    assert 'changed' not in harnesses.get('claude')['efforts']


@pytest.mark.parametrize('event, state', [
    ({'v': 1, 'kind': 'session_start'}, 'idle'),
    ({'v': 1, 'kind': 'turn_start'}, 'working'),
    ({'v': 1, 'kind': 'tool_start', 'tool': 'bash'}, 'working'),
    ({'v': 1, 'kind': 'tool_end', 'tool': 'bash', 'failed': False}, 'working'),
    ({'v': 1, 'kind': 'turn_end', 'outcome': 'completed'}, 'done'),
    ({'v': 1, 'kind': 'turn_end', 'outcome': 'aborted'}, 'idle'),
    ({'v': 1, 'kind': 'turn_end', 'outcome': 'error'}, 'done'),
    ({'v': 1, 'kind': 'session_end'}, 'end'),
    ({'v': 1, 'kind': 'compact', 'reason': 'manual'}, None),
    ({'v': 1, 'kind': 'model', 'model': 'openrouter/x'}, None),
])
def test_lifecycle_state_mapping(event, state):
    assert lifecycle.state(lifecycle.parse(event)) == state


@pytest.mark.parametrize('event, payload', [
    ({'kind': 'session_start'}, {'hook_event_name': 'SessionStart', 'session_id': 's1'}),
    ({'kind': 'turn_start'}, {'hook_event_name': 'UserPromptSubmit', 'session_id': 's1'}),
    ({'kind': 'compact', 'reason': 'threshold'}, {'hook_event_name': 'PreCompact', 'trigger': 'threshold', 'session_id': 's1'}),
    ({'kind': 'turn_end', 'outcome': 'completed', 'summary': 'Done.'},
     {'hook_event_name': 'Stop', 'last_assistant_message': 'Done.', 'session_id': 's1'}),
    ({'kind': 'turn_end', 'outcome': 'error', 'summary': 'Oops'},
     {'hook_event_name': 'Stop', 'last_assistant_message': 'Oops', 'session_id': 's1'}),
    ({'kind': 'tool_end', 'tool': 'bash', 'failed': True, 'error': 'exit 1'},
     {'hook_event_name': 'PostToolUseFailure', 'tool_name': 'bash', 'error': 'exit 1', 'session_id': 's1'}),
    ({'kind': 'session_end'}, {'hook_event_name': 'SessionEnd', 'session_id': 's1'}),
])
def test_lifecycle_progress_signals(event, payload):
    raw = {'v': 1, 'session_id': 's1', **event}
    assert lifecycle.signal_payload(lifecycle.parse(raw)) == payload


@pytest.mark.parametrize('event', [
    {'kind': 'turn_end', 'outcome': 'aborted'},
    {'kind': 'tool_end', 'tool': 'bash', 'failed': False},
    {'kind': 'tool_start', 'tool': 'bash'},
    {'kind': 'model', 'model': 'openrouter/x'},
])
def test_lifecycle_events_without_a_progress_signal(event):
    assert lifecycle.signal_payload(lifecycle.parse({'v': 1, **event})) is None


def test_lifecycle_parse_keeps_valid_fields_and_redacts_free_text():
    secret = 'sk-ant-api03-abcdefghijklmnopqrstuvwxyz'
    event = lifecycle.parse({
        'v': 1, 'kind': 'tool_end', 'session_id': 'abc-123', 'model': 'openrouter/anthropic/claude',
        'provider': 'openrouter', 'cwd': '/repo/project', 'transcript_path': '/home/me/.pi/s.jsonl',
        'tool': 'bash', 'failed': True, 'error': 'failed with ' + secret + '\nsecond line',
        'summary': 'first line\nsecond line',
    })
    assert event['session_id'] == 'abc-123' and event['model'] == 'openrouter/anthropic/claude'
    assert event['provider'] == 'openrouter' and event['tool'] == 'bash' and event['failed'] is True
    assert secret not in event['error'] and '\n' not in event['error']
    assert secret not in event['summary'] and event['summary'] == 'first line'
    assert len(event['error']) <= lifecycle._MAX_TEXT


def test_lifecycle_parse_bounds_long_text_and_ignores_bad_optional_text():
    event = lifecycle.parse({'v': 1, 'kind': 'tool_end', 'tool': 'bash', 'failed': True,
                             'error': 'x' * 5000, 'summary': 'y' * 2000,
                             'transcript_path': '/bad\0path', 'cwd': 42})
    assert len(event['error']) == lifecycle._MAX_TEXT
    assert len(event['summary']) == lifecycle._MAX_SUMMARY
    assert 'transcript_path' not in event and 'cwd' not in event


@pytest.mark.parametrize('raw', [
    None, [], 'event', {}, {'v': 2, 'kind': 'turn_start'}, {'v': 1, 'kind': 'unknown'},
    {'v': 1, 'kind': 'session_start', 'session_id': '../bad'}, {'v': 1, 'kind': 'session_start', 'session_id': 3},
    {'v': 1, 'kind': 'turn_start', 'model': 'bad model'}, {'v': 1, 'kind': 'turn_start', 'provider': 'bad provider'},
    {'v': 1, 'kind': 'tool_start', 'tool': 'bad tool'}, {'v': 1, 'kind': 'tool_end', 'failed': 'yes'},
    {'v': 1, 'kind': 'turn_end', 'outcome': 'unknown'}, {'v': 1, 'kind': 'compact', 'reason': 'other'},
])
def test_lifecycle_parse_refuses_malformed_events(raw):
    with pytest.raises(lifecycle.InvalidEvent):
        lifecycle.parse(raw)


def test_lifecycle_redaction_matches_hook_signal_redaction():
    text = lifecycle.parse({'v': 1, 'kind': 'turn_end', 'summary': 'me@example.com at /home/alice/x'})['summary']
    assert text == redact.redact('me@example.com at /home/alice/x')
