"""The devbox-dev release gate over fake pods and a fake GitHub: snapshot, check and the trial PR."""
import base64
import calendar
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.install import release_gate as gate

TRIAL_APP = ('# The production devbox, in the two-pod layout (devbox v0.3.1, docs/design/session-runtime.md\n'
             'spec:\n  source:\n    repoURL: https://github.com/cvillarr23/devbox.git\n'
             '    targetRevision: v0.3.1\n    path: deploy/kubernetes-workers\n')
TRIAL_BACKUP = ('            - name: backup\n              image: ghcr.io/cvillarr23/devbox:0.3.1\n'
                '            - name: backup\n              image: ghcr.io/cvillarr23/devbox:0.3.1\n')


def found(remembered=None, running=None):
    return {'remembered': remembered or {}, 'running': running or {}}


def test_recorded_keeps_connected_sessions_and_the_conversation_a_running_claude_has():
    live = {'pm': ('connected', 'claude'), 'sh': ('connected', ''), 'gone': ('stopped', 'claude'),
            'quit': ('connected', 'claude')}
    seen = found({'pm': 'c-pm', 'quit': 'c-quit', 'gone': 'c-gone'}, {'pm': ['c-pm']})
    assert gate.recorded(live, seen) == [{'name': 'pm', 'conversation': 'c-pm'},
                                         {'name': 'quit', 'conversation': ''}, {'name': 'sh', 'conversation': ''}]


def test_failures_name_each_session_that_did_not_come_back():
    snapshot = {'sessions': [{'name': 'pm', 'conversation': 'c-pm'}, {'name': 'kid', 'conversation': 'c-kid'},
                             {'name': 'sh', 'conversation': ''}, {'name': 'lost', 'conversation': ''}]}
    live = {'pm': ('connected', 'claude'), 'kid': ('connected', 'claude'), 'sh': ('disconnected', '')}
    seen = found(running={'pm': ['c-pm'], 'kid': ['']})
    assert gate.failures(snapshot, live, seen) == [
        'kid did not resume conversation c-kid', 'sh is disconnected', 'lost is missing']
    live['sh'] = ('connected', '')
    live['lost'] = ('connected', '')
    seen['running']['kid'] = ['c-kid']
    assert gate.failures(snapshot, live, seen) == []


def test_run_check_waits_through_a_restart(monkeypatch):
    snapshot = {'sessions': [{'name': 'pm', 'conversation': 'c-pm'}]}
    answers = iter([subprocess.CalledProcessError(1, 'kubectl', stderr='pod not ready'),
                    {'pm': ('starting', 'claude')}, {'pm': ('connected', 'claude')}])

    def live():
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer
    stale = iter([['devbox-old'], []])
    monkeypatch.setattr(gate, 'stale_pods', lambda taken_at: next(stale, []))
    monkeypatch.setattr(gate, 'live_sessions', live)
    monkeypatch.setattr(gate, 'probe', lambda: found(running={'pm': ['c-pm']}))
    monkeypatch.setattr(gate.time, 'sleep', lambda s: None)
    assert gate.run_check({**snapshot, 'taken_at': 0}, 60) == []


def test_stale_pods_are_the_ones_started_before_the_snapshot(monkeypatch):
    pods = {'items': [{'metadata': {'name': 'devbox-a'}, 'status': {'startTime': '2026-12-17T10:00:00Z'}},
                      {'metadata': {'name': 'devbox-workers-b'}, 'status': {'startTime': '2026-12-17T12:00:00Z'}},
                      {'metadata': {'name': 'devbox-c'}, 'status': {}}]}
    monkeypatch.setattr(gate, 'kubectl', lambda *a, stdin=None: json.dumps(pods))
    eleven = calendar.timegm((2026, 12, 17, 11, 0, 0))
    assert gate.stale_pods(eleven) == ['devbox-a', 'devbox-c']


def test_run_check_gives_up_with_the_last_failures(monkeypatch):
    clock = iter(range(0, 1000, 10))
    monkeypatch.setattr(gate.time, 'time', lambda: next(clock))
    monkeypatch.setattr(gate.time, 'sleep', lambda s: None)
    monkeypatch.setattr(gate, 'live_sessions', lambda: {'pm': ('connected', 'claude')})
    monkeypatch.setattr(gate, 'probe', lambda: found(running={'pm': ['']}))
    monkeypatch.setattr(gate, 'stale_pods', lambda taken_at: [])
    assert gate.run_check({'taken_at': 0, 'sessions': [{'name': 'pm', 'conversation': 'c-pm'}]}, 30) == [
        'pm did not resume conversation c-pm']


def test_snapshot_starts_missing_canaries_and_waits_for_the_claude_conversation(monkeypatch):
    calls, lives = [], iter([{'pm': ('connected', 'claude')}, {'pm': ('connected', 'claude')},
                             {'pm': ('connected', 'claude'), 'gate-claude': ('connected', 'claude'),
                              'gate-shell': ('connected', '')}])
    finds = iter([found(), found(), found({'gate-claude': 'c-g'}, {'gate-claude': ['']})])
    monkeypatch.setattr(gate, 'gateway', lambda method, path, body=None: calls.append((method, path, body)) or
                        {'version': '0.3.2'})
    monkeypatch.setattr(gate, 'live_sessions', lambda: next(lives))
    monkeypatch.setattr(gate, 'probe', lambda: next(finds))
    monkeypatch.setattr(gate.time, 'sleep', lambda s: None)
    snap = gate.take_snapshot()
    assert ('POST', '/api/sessions', {'name': 'gate-shell'}) in calls
    assert [c for c in calls if c[1] == '/api/spawn'][0][2]['name'] == 'gate-claude'
    assert snap['version'] == '0.3.2'
    assert {'name': 'gate-claude', 'conversation': 'c-g'} in snap['sessions']


def test_snapshot_runs_a_pi_canary_when_pi_is_installed(monkeypatch):
    ready = {'pm': ('connected', 'claude'), 'gate-claude': ('connected', 'claude'),
             'gate-shell': ('connected', ''), 'gate-pi': ('connected', 'pi')}
    calls, lives = [], iter([{'pm': ('connected', 'claude')}, ready, ready])
    finds = iter([found(running={}) | {'pi': True}, found(running={}) | {'pi': True},
                  found({'gate-claude': 'c-g', 'gate-pi': 'p-pi'},
                        {'gate-claude': ['c-g'], 'gate-pi': ['p-pi']}) | {'pi': True}])
    monkeypatch.setattr(gate, 'gateway', lambda method, path, body=None: calls.append((method, path, body)) or
                        {'version': '0.3.2'})
    monkeypatch.setattr(gate, 'live_sessions', lambda: next(lives))
    monkeypatch.setattr(gate, 'probe', lambda: next(finds))
    monkeypatch.setattr(gate.time, 'sleep', lambda s: None)
    snap = gate.take_snapshot()
    assert [c for c in calls if c[1] == '/api/spawn' and c[2]['name'] == 'gate-pi'][0][2]['agent'] == 'pi'
    assert {'name': 'gate-pi', 'conversation': 'p-pi'} in snap['sessions']


@pytest.mark.skipif(not Path('/proc').is_dir(), reason='the probe runs in a Linux pod and reads /proc')
def test_probe_reads_resume_records_and_claude_processes(tmp_path, monkeypatch):
    """The probe that runs in the workers pod, against a fake state dir; /proc is the real one,
    where no claude runs in a test zellij session."""
    sessions = tmp_path / 'sessions'
    (sessions / 'pm').mkdir(parents=True)
    (sessions / 'pm' / 'resume.json').write_text(json.dumps({'agent': 'claude', 'session_id': 'c-pm'}))
    (sessions / 'cx').mkdir()
    (sessions / 'cx' / 'resume.json').write_text(json.dumps({'agent': 'codex', 'session_id': 'x'}))
    (sessions / 'pi').mkdir()
    (sessions / 'pi' / 'resume.json').write_text(json.dumps({'agent': 'pi', 'session_id': 'p-pi'}))
    (sessions / 'empty').mkdir()
    out = subprocess.run(['python3', '-c', gate.PROBE], env={'DEVBOX_STATE_DIR': str(tmp_path)},
                         capture_output=True, text=True, check=True).stdout
    assert json.loads(out)['remembered'] == {'pm': 'c-pm', 'pi': 'p-pi'}


def test_trial_files_move_both_pins_and_the_header():
    files = gate.trial_files({gate.TRIAL_APP: TRIAL_APP, gate.TRIAL_BACKUP: TRIAL_BACKUP}, 'v0.3.1', 'v0.3.4')
    assert 'targetRevision: v0.3.4\n' in files[gate.TRIAL_APP] and '(devbox v0.3.4,' in files[gate.TRIAL_APP]
    assert files[gate.TRIAL_BACKUP].count('devbox:0.3.4\n') == 2 and '0.3.1' not in files[gate.TRIAL_BACKUP]
    assert gate.trial_pin(TRIAL_APP) == 'v0.3.1'


class FakeGitHub:
    def __init__(self, open_prs=()):
        self.calls, self.open_prs = [], list(open_prs)

    def __call__(self, method, path, token, body=None, ok_missing=False):
        self.calls.append((method, path, body))
        if path.endswith('/git/ref/heads/main'):
            return {'object': {'sha': 'main-sha'}}
        if '/contents/' in path:
            text = TRIAL_APP if gate.TRIAL_APP in path else TRIAL_BACKUP
            return {'content': base64.b64encode(text.encode()).decode()}
        if path.startswith('/repos/%s/pulls?' % gate.HOMELAB):
            return self.open_prs
        if path.endswith('/git/trees'):
            return {'sha': 'tree'}
        if path.endswith('/git/commits'):
            return {'sha': 'commit'}
        if '/releases?' in path:
            return [{'tag_name': t, 'draft': t == 'v0.3.6'} for t in ('v0.3.6', 'v0.3.5', 'v0.3.4', 'v0.3.3', 'v0.3.2')]
        if method == 'POST' and path.endswith('/pulls'):
            return {'number': 200, 'html_url': 'https://github.com/x/pull/200'}
        return {}


def test_open_trial_pr_commits_both_files_and_supersedes_older_gate_prs(monkeypatch):
    fake = FakeGitHub([{'number': 194, 'head': {'ref': 'devbox-trial-v0.3.2'}},
                       {'number': 150, 'head': {'ref': 'someone-else'}}])
    monkeypatch.setattr(gate, 'github', fake)
    snapshot = {'version': '0.3.2', 'sessions': [{'name': 'pm', 'conversation': 'c'}]}
    url = gate.open_trial_pr('t', 'v0.3.3', {'body': '- Fix (#1)'}, snapshot)
    assert url == 'https://github.com/x/pull/200'
    tree = [c for c in fake.calls if c[1].endswith('/git/trees')][0][2]
    assert {t['path'] for t in tree['tree']} == {gate.TRIAL_APP, gate.TRIAL_BACKUP}
    ref = [c for c in fake.calls if c[1].endswith('/git/refs')][0][2]
    assert ref['ref'] == 'refs/heads/devbox-trial-v0.3.3'
    pr = [c for c in fake.calls if c[0] == 'POST' and c[1].endswith('/pulls')][0][2]
    assert pr['title'] == 'devbox-trial: devbox v0.3.3' and '- Fix (#1)' in pr['body']
    assert ('PATCH', '/repos/%s/pulls/194' % gate.HOMELAB, {'state': 'closed'}) in fake.calls
    assert not any(c[1].endswith('/pulls/150') for c in fake.calls)


@pytest.mark.parametrize('tag', ['v0.3.1', 'v0.3.0'])
def test_open_trial_pr_skips_a_release_trial_already_has(monkeypatch, tag):
    fake = FakeGitHub()
    monkeypatch.setattr(gate, 'github', fake)
    assert gate.open_trial_pr('t', tag, {}, {'sessions': []}) == ''
    assert not any(c[0] == 'POST' for c in fake.calls)


def test_open_trial_pr_reuses_its_own_open_pr(monkeypatch):
    fake = FakeGitHub([{'number': 199, 'head': {'ref': 'devbox-trial-v0.3.3'}, 'html_url': 'u199'}])
    monkeypatch.setattr(gate, 'github', fake)
    assert gate.open_trial_pr('t', 'v0.3.3', {}, {'sessions': []}) == 'u199'
    assert not any(c[0] == 'POST' for c in fake.calls)


@pytest.fixture
def app_env(monkeypatch):
    monkeypatch.setenv('RELEASE_APP_ID', '1')
    monkeypatch.setenv('RELEASE_APP_KEY', 'key')
    monkeypatch.setenv('RELEASE_GATE_REVISION', 'rel-sha')
    monkeypatch.setattr(gate, 'app_token', lambda: 't')
    fake = FakeGitHub()
    monkeypatch.setattr(gate, 'github', lambda m, p, t, body=None, ok_missing=False: (
        {'sha': 'rel-sha'} if '/commits/' in p else fake(m, p, t, body, ok_missing)))
    return fake


def test_report_posts_a_failure_status_and_opens_no_pr(app_env):
    gate.report({'sessions': []}, 'v0.3.3', ['pm is disconnected'], 0)
    status = [c for c in app_env.calls if '/statuses/' in c[1]][0]
    assert status[1].endswith('/statuses/rel-sha')
    assert status[2] == {'state': 'failure', 'context': 'devbox-dev gate', 'description': 'pm is disconnected'}
    assert not any('/pulls' in c[1] for c in app_env.calls)


def test_report_marks_releases_devbox_dev_skipped(app_env, monkeypatch):
    monkeypatch.setattr(gate, 'published_release', lambda token, tag, wait: {'body': 'notes'})
    monkeypatch.setattr(gate, 'open_trial_pr', lambda token, tag, release, snap: app_env.calls.append(('PR', snap)))
    gate.report({'version': '0.3.2', 'sessions': []}, 'v0.3.5', [], 0)
    statuses = [c[2] for c in app_env.calls if '/statuses/' in c[1]]
    assert statuses[0]['state'] == 'success'
    assert [s['state'] for s in statuses[1:]] == ['error', 'error']  # v0.3.3 and v0.3.4
    assert 'went on to v0.3.5' in statuses[1]['description']
    assert [c[1] for c in app_env.calls if c[0] == 'PR'][0]['skipped'] == ['v0.3.3', 'v0.3.4']


def test_desktop_app_releases_are_not_gated(monkeypatch):
    tags = ['desktop-v0.3.4', 'v0.3.4', 'desktop-v0.3.3', 'v0.3.3', 'v0.3.2']
    monkeypatch.setattr(gate, 'github', lambda *args, **kw: [{'tag_name': tag} for tag in tags])
    assert gate.skipped_releases('t', '0.3.2', 'v0.3.5') == ['v0.3.3', 'v0.3.4']


def test_trial_body_names_the_skipped_releases():
    body = gate.trial_body('v0.3.5', {'body': 'x'}, {'version': '0.3.2', 'sessions': [], 'skipped': ['v0.3.3']})
    assert 'straight from 0.3.2 to v0.3.5, so v0.3.3 never ran there' in body


def test_report_leaves_a_deploy_that_is_not_the_release_alone(app_env, monkeypatch):
    monkeypatch.setenv('RELEASE_GATE_REVISION', 'pr-head')
    gate.report({'sessions': []}, 'v0.3.3', [], 0)
    assert app_env.calls == []


def test_report_needs_the_app_credentials(app_env, monkeypatch):
    monkeypatch.delenv('RELEASE_APP_KEY')
    monkeypatch.setattr(gate, 'app_token', lambda: pytest.fail('no token without credentials'))
    gate.report({'sessions': []}, 'v0.3.3', [], 0)
    assert app_env.calls == []


def test_app_token_signs_a_jwt_for_the_repo_installation(monkeypatch):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    monkeypatch.setenv('RELEASE_APP_ID', '42')
    monkeypatch.setenv('RELEASE_APP_KEY', pem)
    seen = []

    def github(method, path, token, body=None, ok_missing=False):
        seen.append(gate.jwt.decode(token, key.public_key(), algorithms=['RS256'])['iss'])
        return {'id': 7} if path.endswith('/installation') else {'token': 'ghs_x'}
    monkeypatch.setattr(gate, 'github', github)
    assert gate.app_token() == 'ghs_x' and seen == ['42', '42']
