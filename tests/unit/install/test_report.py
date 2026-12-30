import os
import time
from urllib.parse import parse_qs, urlparse

import pytest

from devbox.store import events
from devbox.install import report
from devbox.redact import redact

TOOLS = {'claude': {'available': True, 'ok': True, 'version': '2.0.1'},
         'ttyd': {'available': False}, 'gh': {'available': True, 'ok': False, 'version': 'gh 2.1'}}
DOCTOR = {'platform': {'system': 'Darwin', 'machine': 'arm64'}, 'confinement': {'apparmor': None, 'seccomp': None},
          'sandbox': {'supported': True}, 'tools': TOOLS,
          'agent_settings': {'claude': {'hooks': True}, 'codex': {'hooks': False}},
          'sessions': [{'name': 'acme-billing', 'connection': 'connected',
                        'agents': [{'agent': 'claude', 'state': 'working'}]}]}


@pytest.fixture
def doctor():
    return {'reachable': True, 'data': DOCTOR}


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    return tmp_path


@pytest.fixture(autouse=True)
def clean_env(state, monkeypatch):
    for name in (*report.NETWORK_VARS, 'DEVBOX_NATIVE', 'DEVBOX_REMOTE', 'DEVBOX_SERVER_LOG'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('HOME', str(state))


def test_sections_keep_a_stable_order(doctor):
    sections = report.build(doctor)
    assert [s['id'] for s in sections] == ['version', 'doctor', 'environment', 'sessions', 'errors']
    text = report.render(sections)
    headers = [line for line in text.splitlines() if line.startswith('## ')]
    assert headers == ['## devbox', '## doctor', '## environment', '## sessions', '## recent errors']


def test_doctor_lines_say_ok_fail_or_missing(doctor):
    lines = report.build(doctor)[1]['lines']
    assert 'claude ok 2.0.1' in lines and 'gh FAIL gh 2.1' in lines and 'ttyd missing' in lines
    assert 'codex hooks missing' in lines


def test_environment_reports_presence_and_names_only(doctor, monkeypatch, state):
    (state / '.codex').mkdir()
    (state / '.codex/auth.json').write_text('{"secret": "hunter2hunter2"}')
    monkeypatch.setenv('HTTPS_PROXY', 'http://user:pw@proxy.corp:3128')
    text = report.render(report.build(doctor))
    assert '~/.codex/auth.json present' in text and '~/.vault-token absent' in text
    assert 'HTTPS_PROXY set' in text and 'NO_PROXY unset' in text
    assert 'hunter2' not in text and 'proxy.corp' not in text


def test_session_names_are_aliased_unless_requested(doctor):
    assert 'acme-billing' not in report.render(report.build(doctor))
    assert 'session-1 agent claude state working connection connected' in report.render(report.build(doctor))
    assert 'acme-billing' in report.render(report.build(doctor, real_names=True))


def test_errors_come_from_event_logs_and_the_gateway_log(doctor, state, monkeypatch):
    events.append('acme-billing', 'user_action', action='merge', result='failed:boom at https://intranet.corp/x')
    events.append('acme-billing', 'user_action', action='answer', result='delivered')
    log = state / 'gateway.log'
    log.write_text('ok\nERROR token=abc123abc123 broke\n')
    monkeypatch.setenv('DEVBOX_SERVER_LOG', str(log))
    lines = report.build(doctor)[4]['lines']
    assert any('merge failed:boom' in line and 'intranet' not in line for line in lines)
    assert not any('delivered' in line for line in lines)
    assert any(line.startswith('server ERROR') and 'abc123' not in line for line in lines)


def test_since_drops_older_errors(doctor):
    events.append('acme-billing', 'user_action', action='merge', result='failed:old')
    time.sleep(0.01)
    assert report.build(doctor, since=0.001)[4]['lines'] == ['none']
    assert 'failed:old' in report.build(doctor, since=3600)[4]['lines'][0]


def test_server_down_uses_saved_sessions(state, monkeypatch):
    (state / 'state').mkdir()
    (state / 'state/runtime.json').write_text('{"acme-billing": {}}')
    down = {'reachable': False, 'data': {k: v for k, v in DOCTOR.items() if k != 'sessions'}}
    text = report.render(report.build(down))
    assert 'server unreachable' in text and 'session-1 agent unknown' in text


def test_report_stays_within_the_line_cap(doctor):
    big = {**DOCTOR, 'sessions': [{'name': f's{i}', 'connection': 'connected', 'agents': []} for i in range(400)]}
    text = report.render(report.build({'reachable': True, 'data': big}))
    assert len(text.splitlines()) <= report.MAX_LINES


def test_a_known_secret_in_any_source_never_reaches_the_report(doctor, monkeypatch, state):
    secret = 'sk-' + 'ant-api03-SUPERSECRETVALUE'
    events.append('acme-billing', 'user_action', action='x', result=f'failed:{secret} /Users/ada/x ada@corp.com')
    monkeypatch.setenv('DEVBOX_IMAGE', f'ghcr.io/x:{secret}')
    full = report.render(report.build(doctor, real_names=True))
    assert 'SUPERSECRET' not in full and '/Users/ada' not in full and 'ada@corp.com' not in full


def test_issue_url_carries_the_whole_report_when_small(doctor):
    sections = report.build(doctor)
    url, body, full = report.issue(sections, 'it broke')
    query = parse_qs(urlparse(url).query)
    assert urlparse(url).path == '/cvillarr23/devbox/issues/new'
    assert query['template'] == [report.TEMPLATE] and query['title'] == ['it broke']
    assert query['body'] == [body] and full is None and len(url) <= report.URL_CAP


def test_oversized_report_gets_a_summary_url_and_a_full_clipboard_text(doctor, monkeypatch):
    monkeypatch.setattr(report, 'URL_CAP', 3000)
    events_text = 'x' * 150
    for i in range(20):
        events.append('acme-billing', 'user_action', action=f'a{i}', result='failed:' + events_text)
    sections = report.build(doctor)
    url, body, full = report.issue(sections, 'it broke')
    assert len(url) <= 3000 and full is not None and len(full) > len(body)
    assert 'Full report is on the clipboard' in body and 'gh FAIL' in body
    query = parse_qs(urlparse(url).query)
    for text in (query['body'][0], full):
        assert redact(text) == text


def test_selected_sections_limit_what_is_sent(doctor):
    _, body, _ = report.issue(report.build(doctor), 't', ['version'])
    assert '## devbox' in body and '## sessions' not in body and 'claude ok' not in body


def test_doctor_section_shows_codex_login_state_only():
    lines = report.doctor_section({'data': {**DOCTOR, 'logins': {'codex': {'checked': True, 'logged_in': False, 'detail': 'Not logged in as x@example.com'}}}})
    assert 'codex login no' in lines and not any('example.com' in line for line in lines)
    lines = report.doctor_section({'data': {**DOCTOR, 'logins': {'codex': {'checked': False}}}})
    assert 'codex login unknown' in lines
    assert not any('login' in line for line in report.doctor_section({'data': DOCTOR}))


def test_doctor_section_shows_whether_the_gateway_can_read_github():
    github = {'api': {'ok': False, 'kind': 'auth', 'reason': 'not logged in', 'since': 1, 'at': 2}}
    lines = report.doctor_section({'data': {**DOCTOR, 'github': github}})
    assert 'github api FAIL auth: not logged in' in lines
    assert 'github api ok' in report.doctor_section({'data': {**DOCTOR, 'github': {'api': {'ok': True}}}})
    assert not any(line.startswith('github') for line in report.doctor_section({'data': DOCTOR}))


def test_doctor_section_shows_the_compaction_size_each_role_gets():
    lines = report.doctor_section({'data': {**DOCTOR, 'autocompact': {'worker': 250_000, 'pm': None}}})
    assert 'autocompact worker 250000' in lines and 'autocompact pm off' in lines
    assert not any(line.startswith('autocompact') for line in report.doctor_section({'data': DOCTOR}))


def test_doctor_section_shows_pi_state_and_never_a_key():
    pi = {'version': '1.12.0', 'supported': True, 'extension': '/app/devbox/agents/pi_extension.js',
          'extension_version': 1, 'providers': [{'kind': 'openrouter', 'configured': True},
                                                {'kind': 'claude_bridge', 'configured': False}],
          'process_detection': True}
    lines = report.doctor_section({'data': {**DOCTOR, 'pi': pi}})
    assert 'pi ok 1.12.0' in lines
    assert 'pi extension /app/devbox/agents/pi_extension.js v1' in lines
    assert 'pi provider openrouter configured' in lines and 'pi provider claude_bridge no' in lines
    assert 'pi process detection ok' in lines
    failed = report.doctor_section({'data': {**DOCTOR, 'pi': {**pi, 'supported': False, 'version': '',
                                                              'process_detection': False}}})
    assert 'pi FAIL' in failed and 'pi process detection FAIL' in failed
    assert not any(line.startswith('pi') for line in report.doctor_section({'data': DOCTOR}))


def test_doctor_section_shows_telemetry_warnings():
    lines = report.doctor_section({'data': {**DOCTOR, 'telemetry': {'warnings': ['one application']}}})
    assert 'telemetry WARN one application' in lines
    for data in (DOCTOR, {**DOCTOR, 'telemetry': {}}, {**DOCTOR, 'telemetry': {'warnings': []}}):
        assert not any(line.startswith('telemetry') for line in report.doctor_section({'data': data}))
