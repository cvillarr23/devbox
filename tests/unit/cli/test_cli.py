import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys

import pytest

from devbox.cli import cli
from devbox.install import bootstrap
from devbox.install import diagnostics
import io
from devbox.cli import mcp_server
from devbox.remote import remote
from devbox.store import events

DETECTION_VARS = ('DEVBOX_SESSION', 'ZELLIJ_SESSION_NAME', 'CLAUDE_CODE_SESSION_ID',
                  'CODEX_THREAD_ID', 'CODEX_SESSION_ID')


def run_remote_doctor(monkeypatch, capsys, *argv):
    for var in DETECTION_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv('DEVBOX_REMOTE', '1')
    monkeypatch.setattr('sys.argv', ['cli.py', 'devbox', 'doctor', *argv])
    cli.main()
    return json.loads(capsys.readouterr().out)


def test_remote_doctor_without_session_reports_the_target(state, monkeypatch, capsys):
    monkeypatch.setattr(diagnostics, 'report', lambda: {'platform': {'machine': 'x'}})
    monkeypatch.setattr(remote, 'queue_request', lambda *a: (_ for _ in ()).throw(AssertionError('relayed')))
    assert run_remote_doctor(monkeypatch, capsys) == {'platform': {'machine': 'x'}, 'session': None}


def test_remote_doctor_uses_explicit_session_through_the_relay(state, monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(remote, 'queue_request', lambda op, args: seen.append((op, args)) or {'session': 'work'})
    assert run_remote_doctor(monkeypatch, capsys, '--session', 'work') == {'session': 'work'}
    assert seen == [('doctor', {})]


def run_kill(monkeypatch, capsys, *argv, answer='y'):
    seen = []
    monkeypatch.setattr(cli, 'current_session', lambda explicit=None: {'session': 'pm', 'pane': '1'})
    monkeypatch.setattr(cli, 'invoke', lambda s, op, args: seen.append((s, op, args)) or (
        {'would_end': ['a']} if args.get('dry_run') else {'ended': list(args['names']) or ['a']}))
    monkeypatch.setattr('builtins.input', lambda prompt='': answer)
    monkeypatch.setattr('sys.argv', ['cli.py', 'devbox', 'kill', *argv])
    cli.main()
    return seen, capsys.readouterr().out


def run_membership_cli(monkeypatch, capsys, *argv):
    seen = []
    monkeypatch.setattr(cli, 'current_session', lambda explicit=None: {'session': 'pm', 'pane': '1'})
    monkeypatch.setattr(cli, 'invoke', lambda s, op, args: seen.append((s, op, args)) or {'child': args['session'] or 'pm', 'parent': ''})
    monkeypatch.setattr('sys.argv', ['cli.py', 'devbox', *argv])
    cli.main()
    return seen, capsys.readouterr().out


def test_detach_child_does_not_crash_and_sends_no_parent(monkeypatch, capsys):
    seen, out = run_membership_cli(monkeypatch, capsys, 'detach', 'kid')
    assert seen == [('pm', 'membership', {'action': 'detach', 'session': 'kid'})]
    assert 'kid is detached' in out


def test_detach_self_does_not_crash(monkeypatch, capsys):
    seen, _ = run_membership_cli(monkeypatch, capsys, 'detach')
    assert seen == [('pm', 'membership', {'action': 'detach', 'session': ''})]


def test_kill_names_invokes_runtime_kill(monkeypatch, capsys):
    seen, out = run_kill(monkeypatch, capsys, 'a', 'b')
    assert seen == [('pm', 'kill', {'names': ['a', 'b'], 'self': False, 'children': False})]
    assert 'ended a' in out


def test_kill_self_adds_caller(monkeypatch, capsys):
    seen, out = run_kill(monkeypatch, capsys, '--self')
    assert seen[0][2]['names'] == ['pm'] and seen[0][2]['self'] is True


def test_kill_children_confirms(monkeypatch, capsys):
    seen, out = run_kill(monkeypatch, capsys, '--children')
    assert [a.get('dry_run') for _, _, a in seen] == [True, None] and 'Will end: a' in out
    seen, _ = run_kill(monkeypatch, capsys, '--children', '--yes')
    assert len(seen) == 1
    import pytest
    with pytest.raises(ValueError, match='Cancelled'):
        run_kill(monkeypatch, capsys, '--children', answer='n')


def test_kill_needs_a_target(monkeypatch, capsys):
    import pytest
    with pytest.raises(ValueError):
        run_kill(monkeypatch, capsys)


def workers_pod(tmp_path, monkeypatch, helper=True, sock=None):
    """No gateway control socket; the helper installed or not."""
    monkeypatch.setenv('DEVBOX_REMOTE', '')  # restored after the test, though the CLI sets it
    monkeypatch.setenv('DEVBOX_SOCKET', str(sock or tmp_path / 'absent.sock'))
    monkeypatch.setattr(cli, 'HELPER', tmp_path / 'remote.py')
    if helper:
        cli.HELPER.write_text('')
    seen = []
    monkeypatch.setattr(remote, 'queue_request', lambda op, args: seen.append((op, args)) or {'ended': args['names']})
    return seen


def test_cli_on_workers_uses_the_relay(state, tmp_path, monkeypatch, capsys):
    seen = workers_pod(tmp_path, monkeypatch)
    monkeypatch.setenv('DEVBOX_SESSION', 'pm')
    monkeypatch.setattr('sys.argv', ['cli.py', 'devbox', 'kill', 'a'])
    cli.main()
    assert seen == [('kill', {'names': ['a'], 'self': False, 'children': False})]


def test_mcp_on_workers_uses_the_relay(state, tmp_path, monkeypatch):
    seen = workers_pod(tmp_path, monkeypatch)
    monkeypatch.setattr(cli, 'current_session', lambda explicit=None: {'session': 'pm', 'pane': '1'})
    call = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
            'params': {'name': 'session_kill', 'arguments': {'names': ['a']}}}
    out = io.StringIO()
    mcp_server.serve(io.StringIO(json.dumps(call) + '\n'), out)
    assert seen == [('kill', {'names': ['a'], 'self': False})]
    assert 'error' not in json.loads(out.getvalue())


def test_a_served_socket_keeps_the_socket(state, tmp_path, monkeypatch, short_dir):
    workers_pod(tmp_path, monkeypatch, sock=Path(short_dir) / 'absent.sock')
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(os.path.join(short_dir, 'absent.sock'))
    server.listen()
    try:
        cli.use_relay_without_socket()
    finally:
        server.close()
    assert os.environ['DEVBOX_REMOTE'] == ''


def test_a_dead_socket_file_falls_back_to_the_relay(state, tmp_path, monkeypatch, short_dir):
    workers_pod(tmp_path, monkeypatch, sock=Path(short_dir) / 'absent.sock')
    dead = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    dead.bind(os.path.join(short_dir, 'absent.sock'))  # bound, never listening, like a stopped server's
    dead.close()
    cli.use_relay_without_socket()
    assert os.environ['DEVBOX_REMOTE'] == '1'


def test_a_native_mac_gateway_never_relays_to_a_helper(state, tmp_path, monkeypatch):
    workers_pod(tmp_path, monkeypatch)
    monkeypatch.setenv('DEVBOX_NATIVE', '1')
    cli.use_relay_without_socket()
    assert os.environ['DEVBOX_REMOTE'] == ''


def test_no_socket_and_no_helper_is_a_clear_error(state, tmp_path, monkeypatch):
    workers_pod(tmp_path, monkeypatch, helper=False)
    cli.use_relay_without_socket()
    with pytest.raises(RuntimeError, match='absent.sock and no helper relay'):
        cli.invoke('pm', 'kill', {'names': ['a']})


def test_events_on_a_remote_target_go_through_the_relay(state, monkeypatch, capsys):
    for var in DETECTION_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv('DEVBOX_REMOTE', '1')
    seen = []
    monkeypatch.setattr(remote, 'queue_request', lambda op, args: seen.append((op, args)) or {'events': [{'type': 'child_ended'}]})
    monkeypatch.setattr('sys.argv', ['cli.py', 'devbox', 'events', '--session', 'work', '--type', 'child_ended'])
    cli.main()
    assert seen == [('events', {'type': 'child_ended', 'limit': 100})]
    assert json.loads(capsys.readouterr().out) == {'type': 'child_ended'}


def run_report(monkeypatch, capsys, *argv, down=False):
    for var in DETECTION_VARS:
        monkeypatch.delenv(var, raising=False)
    doctor = {'platform': {'system': 'Linux', 'machine': 'x86_64'}, 'confinement': {}, 'sandbox': {'supported': False},
              'tools': {}, 'agent_settings': {}}
    if down:
        monkeypatch.setattr(cli, 'run_doctor', lambda args: (_ for _ in ()).throw(RuntimeError('no server')))
    else:
        monkeypatch.setattr(cli, 'run_doctor', lambda args: doctor)
    monkeypatch.setattr(diagnostics, 'report', lambda: doctor)
    monkeypatch.setattr('sys.argv', ['cli.py', 'devbox', 'report', *argv])
    with pytest.raises(SystemExit) as stop:
        cli.main()
    return stop.value.code, capsys.readouterr()


def test_report_prints_a_fenced_redacted_block(state, monkeypatch, capsys):
    monkeypatch.setenv('DEVBOX_IMAGE', 'ghcr.io/x:sk-' + 'ant-api03-SECRETSECRET')
    code, out = run_report(monkeypatch, capsys)
    assert code == 0 and out.out.startswith('```\n## devbox') and out.out.rstrip().endswith('```')
    assert 'SECRETSECRET' not in out.out


def test_report_works_with_the_server_down(state, monkeypatch, capsys):
    code, out = run_report(monkeypatch, capsys, '--no-errors', down=True)
    assert code == 0 and 'server unreachable' in out.out and '## recent errors' not in out.out


def test_report_issue_opens_the_prefilled_link_in_the_local_browser(state, monkeypatch, capsys):
    opened = []
    monkeypatch.setattr(cli, 'open_url', lambda session, url, target: opened.append((session, url, target)))
    monkeypatch.setattr(cli, 'current_session', lambda explicit=None: {'session': 'dev'})
    code, out = run_report(monkeypatch, capsys, '--issue', '--yes', '--title', 'it broke')
    assert code == 0 and opened[0][0] == 'dev' and opened[0][2] == 'local'
    assert opened[0][1].startswith('https://github.com/cvillarr23/devbox/issues/new?template=bug_report.yml&title=it+broke')
    assert '## devbox' in out.out


def test_report_issue_without_confirmation_opens_nothing(state, monkeypatch, capsys):
    monkeypatch.setattr(cli, 'open_url', lambda *a: pytest.fail('opened'))
    monkeypatch.setattr('sys.stdin', io.StringIO(''))
    monkeypatch.setattr('sys.argv', ['cli.py', 'devbox', 'report', '--issue'])
    with pytest.raises(ValueError, match='--yes'):
        run_report(monkeypatch, capsys, '--issue')


def test_report_issue_declined_opens_nothing(state, monkeypatch, capsys):
    monkeypatch.setattr(cli, 'open_url', lambda *a: pytest.fail('opened'))
    monkeypatch.setattr(cli, '_confirmed', lambda args: False)
    code, out = run_report(monkeypatch, capsys, '--issue')
    assert code == 1 and 'nothing was opened' in out.err


def test_report_issue_prints_the_link_when_the_browser_cannot_be_reached(state, monkeypatch, capsys):
    def fail(*args):
        raise RuntimeError('no server')
    monkeypatch.setattr(cli, 'open_url', fail)
    monkeypatch.setattr(cli, 'current_session', lambda explicit=None: {'session': 'dev'})
    code, out = run_report(monkeypatch, capsys, '--issue', '--yes')
    assert code == 0 and 'Open this link in your browser:\nhttps://github.com/' in out.err


def run_bundled(tmp_path, *argv, **env):
    """Run Python on ARGV beside a copy of the helper bundle's files alone, as a remote target has them.
    A variable given as None is left unset."""
    app = tmp_path / 'bundle'
    for name in bootstrap.BUNDLE_APP_FILES:
        (app / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(bootstrap.ROOT / name, app / name)
    env = {'PATH': '/usr/bin:/bin', 'HOME': str(tmp_path), 'DEVBOX_REMOTE': '1',
           'DEVBOX_STATE_DIR': str(tmp_path / 'state'),
           'DEVBOX_SOCKET': str(tmp_path / 'absent.sock'), **env}
    return subprocess.run([sys.executable, '-I', *argv], cwd=app, capture_output=True, text=True, timeout=60,
                          env={k: v for k, v in env.items() if v is not None})


@pytest.mark.parametrize('env', [{}, {'DEVBOX_SESSION': 'work', 'DEVBOX_RELAY_WAIT': '1'}],
                         ids=['no session', 'gateway offline'])
def test_the_helper_bundle_alone_prints_a_report(tmp_path, env):
    done = run_bundled(tmp_path, 'cli.py', 'devbox', 'report', **env)
    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith('```\n## devbox') and '## recent errors' in done.stdout
    assert 'install type ssh target' in done.stdout and 'server unreachable' in done.stdout


def test_the_helper_bundle_alone_copies_a_long_report(tmp_path):
    code = "import sys; sys.path.insert(0, '.'); from devbox.cli import cli; print(cli.copy_to_clipboard('full report'))"
    done = run_bundled(tmp_path, '-c', code, DEVBOX_CLIP_TTY='/dev/null')
    assert done.stdout == 'True\n', done.stderr


def test_the_helper_bundle_alone_reads_git_status(tmp_path):
    done = run_bundled(tmp_path, 'remote.py', 'git-status', 'work', str(tmp_path))
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == {'state': 'none', 'cwd': str(tmp_path)}


@pytest.mark.parametrize('command', ['bao-elevate', 'ssh-elevated'])
def test_the_helper_bundle_alone_shows_elevation_help(tmp_path, command):
    done = run_bundled(tmp_path, 'cli.py', 'devbox', command, '--help')
    assert done.returncode == 0, done.stderr
    assert done.stdout.startswith(f'usage: devbox {command} ')


@pytest.mark.parametrize('argv', [('bao-elevate', '--reason', 'x'), ('ssh-elevated', '--reason', 'x', 'box', '--', 'true')],
                         ids=['bao-elevate', 'ssh-elevated'])
def test_the_helper_bundle_alone_says_elevation_is_not_configured(tmp_path, argv):
    done = run_bundled(tmp_path, 'cli.py', 'devbox', *argv, DEVBOX_SESSION='work')
    assert done.returncode == 1
    assert done.stderr.startswith(f'devbox: {argv[0]} is not configured: ') and done.stderr.count('\n') == 1


def write_target_token(home):
    """An elevated token where a target's helper keeps its state when DEVBOX_STATE_DIR is unset."""
    token = home / '.local/state/devbox/sessions/work/bao-token'
    token.parent.mkdir(parents=True)
    token.write_text('elevated')


def test_bundled_bao_elevate_uses_the_targets_state_dir(tmp_path):
    write_target_token(tmp_path)
    done = run_bundled(tmp_path, 'cli.py', 'devbox', 'bao-elevate', '--session', 'work', '--exec', '--',
                       'sh', '-c', 'echo $BAO_TOKEN', DEVBOX_STATE_DIR=None)
    assert done.stdout == 'elevated\n', done.stderr


def test_bundled_ssh_elevated_uses_the_targets_state_dir(tmp_path):
    write_target_token(tmp_path)
    done = run_bundled(tmp_path, 'cli.py', 'devbox', 'ssh-elevated', '--session', 'work', '--path', 'secret/x', 'box',
                       '--', 'true', DEVBOX_STATE_DIR=None, BAO_ADDR='http://127.0.0.1:1')
    assert done.returncode == 1 and 'cannot reach 127.0.0.1:1' in done.stderr


def test_remote_report_shows_its_own_session_and_errors(state, monkeypatch, capsys):
    for var in DETECTION_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv('DEVBOX_REMOTE', '1')
    monkeypatch.setenv('DEVBOX_SESSION', 'work')
    events.append('work', 'user_action', action='merge', result='failed:boom')
    monkeypatch.setattr(remote, 'queue_request', lambda op, args: {
        'platform': {'system': 'Linux', 'machine': 'x86_64'}, 'confinement': {}, 'sandbox': {'supported': False},
        'tools': {}, 'agent_settings': {}, 'session': 'work', 'environment': 'box', 'connection': 'connected',
        'agents': [{'agent': 'claude', 'state': 'working', 'pane': '0'}]})
    monkeypatch.setattr('sys.argv', ['cli.py', 'devbox', 'report'])
    with pytest.raises(SystemExit) as stop:
        cli.main()
    out = capsys.readouterr().out
    assert stop.value.code == 0 and 'server reachable' in out
    assert 'session-1 agent claude state working connection connected' in out and 'merge failed:boom' in out


def test_spawn_prints_the_server_warning_to_stderr(monkeypatch, capsys):
    import argparse
    from devbox.cli import cli
    monkeypatch.setattr(cli, 'spawn_session', lambda data: {'name': 'boss-1', 'url': 'u', 'warning': 'codex reports no login'})
    args = argparse.Namespace(prompt='go', name=None, environment=None, cwd=None, worktree=None, agent='codex', model=None,
                              effort=None, permission_mode=None, issue=None, json=False)
    cli.run_spawn(args)
    out, err = capsys.readouterr()
    assert out == 'boss-1\nu\n' and err == 'devbox: warning: codex reports no login\n'


def update_info(**extra):
    return {'current': '0.3.0', 'available': True, 'kind': 'native', 'error': None,
            'latest': {'version': '0.3.1', 'url': 'https://example/r', 'verified': True},
            'instructions': {'text': 'x', 'commands': ['docker compose pull && docker compose up -d']},
            'safe': {'ok': True, 'reason': ''}, **extra}


def run_update(monkeypatch, info, *argv):
    ran = []
    monkeypatch.setattr(cli, 'request', lambda path, data=None: info)
    monkeypatch.setattr(cli.subprocess, 'run', lambda command: ran.append(command) or type('R', (), {'returncode': 0}))
    monkeypatch.setattr('sys.argv', ['cli.py', 'devbox', 'update', *argv])
    with pytest.raises(SystemExit) as exit_:
        cli.main()
    return exit_.value.code, ran


def test_update_runs_the_installed_installer_for_the_offered_release(monkeypatch, capsys):
    monkeypatch.setenv('DEVBOX_STATE_DIR', '/state')
    code, ran = run_update(monkeypatch, update_info(), '--yes')
    assert code == 0
    assert ran[0][1].endswith('scripts/install-macos.sh') and ran[0][2:4] == ['--version', '0.3.1']
    assert Path(ran[0][1]).is_file()  # the release's own installer, wherever cli.py lives
    assert ran[0][4:] == ['--status-file', '/state/update-status.json', '--require-verified']


def test_update_check_and_a_busy_gateway_install_nothing(monkeypatch, capsys):
    assert run_update(monkeypatch, update_info(), '--check') == (0, [])
    assert 'devbox 0.3.1 is available; this is 0.3.0' in capsys.readouterr().out
    busy = update_info(safe={'ok': False, 'reason': 'pm is working'})
    assert run_update(monkeypatch, busy, '--yes') == (1, [])
    assert 'Not now: pm is working' in capsys.readouterr().err
    assert run_update(monkeypatch, busy, '--yes', '--force')[1]


def test_update_on_docker_prints_the_commands(monkeypatch, capsys):
    assert run_update(monkeypatch, update_info(kind='docker'), '--yes') == (0, [])
    assert '  docker compose pull && docker compose up -d' in capsys.readouterr().out


def test_update_refuses_an_unverified_release_without_the_flag(monkeypatch):
    info = update_info(latest={'version': '0.3.1', 'verified': False})
    monkeypatch.setattr(cli, 'request', lambda path, data=None: info)
    monkeypatch.setattr('sys.argv', ['cli.py', 'devbox', 'update', '--yes'])
    with pytest.raises(ValueError, match='no signed checksums'):
        cli.main()
    code, ran = run_update(monkeypatch, info, '--yes', '--allow-unverified')
    assert '--require-verified' not in ran[0]


def test_session_set_sends_only_the_flags_given(monkeypatch, capsys):
    sent = []
    monkeypatch.setattr(cli, 'current_session', lambda explicit: {'session': 's1'})
    monkeypatch.setattr(cli, 'invoke', lambda session, op, data: sent.append((session, op, data)) or {'title': 'T'})
    monkeypatch.setattr('sys.argv', ['cli.py', 'devbox', 'session', 'set', '--title', 'T', '--pr', 'acme/web#1', '--pr', 'acme/api#2'])
    cli.main()
    assert sent == [('s1', 'session-set', {'title': 'T', 'add_pr': ['acme/web#1', 'acme/api#2']})]


def run_succeed_cli(monkeypatch, capsys, *argv, status=None):
    """`devbox succeed ARGV` against a fake gateway whose status widget holds STATUS (None: no block)."""
    seen = []

    def invoke(session, op, args):
        seen.append((session, op, args))
        if op == 'widget' and args['action'] == 'get':
            return {'items': [status] if status else []}
        if op == 'widget' and args['action'] == 'set':
            return {'items': args['items']}
        if op == 'widget':
            return {'changes': [{'after': {'id': 'j1'}}]}
        return {'successor': 'pm-2', 'url': 'http://x/view/pm-2', 'parent': '', 'moved': ['a', 'b'], 'failed': [], 'timeout': 180}
    monkeypatch.setattr(cli, 'current_session', lambda explicit=None: {'session': 'pm', 'pane': '1'})
    monkeypatch.setattr(cli, 'invoke', invoke)
    monkeypatch.setattr('sys.argv', ['cli.py', 'devbox', 'succeed', *argv])
    cli.main()
    return seen, capsys.readouterr().out


def test_succeed_refuses_without_a_hand_off_to_start_from(monkeypatch, capsys):
    with pytest.raises(ValueError, match='write a hand-off first'):
        run_succeed_cli(monkeypatch, capsys)


def test_succeed_writes_the_hand_off_before_asking_for_a_successor(monkeypatch, capsys, tmp_path):
    notes = tmp_path / 'notes.md'
    notes.write_text('Watch kid2.')
    seen, out = run_succeed_cli(monkeypatch, capsys, '--goal', 'Ship it', '--next', 'merge', '--prompt-file', str(notes),
                                '--timeout', '5m', '--model', 'opus')
    ops = [op if op != 'widget' else 'widget-' + args['action'] for _, op, args in seen]
    assert ops.index('widget-set') < ops.index('succeed')
    [(_, _, sent)] = [s for s in seen if s[1] == 'succeed']
    assert sent == {'notes': 'Watch kid2.', 'timeout': 300.0, 'model': 'opus'}
    assert out.splitlines()[:3] == ['pm-2', 'http://x/view/pm-2', 'children moved: a, b']


def test_succeed_uses_an_existing_hand_off(monkeypatch, capsys):
    seen, _ = run_succeed_cli(monkeypatch, capsys, '--json', status={'id': 'status', 'goal': 'g', 'state': '', 'next': ''})
    assert [op for _, op, _ in seen] == ['widget', 'succeed']


def test_spawn_and_succeed_accept_pi(monkeypatch, capsys):
    sent = []
    monkeypatch.setattr(cli, 'spawn_session', lambda data: sent.append(data) or {'name': 'pi-1', 'url': 'u'})
    monkeypatch.setattr('sys.argv', ['cli.py', 'devbox', 'spawn', '--agent', 'pi', '--model', 'openrouter/x', '--prompt', 'go'])
    cli.main()
    assert sent[0]['agent'] == 'pi'
    seen, _ = run_succeed_cli(monkeypatch, capsys, '--agent', 'pi', status={'id': 'status', 'goal': 'g', 'state': '', 'next': ''})
    [(_, _, request)] = [s for s in seen if s[1] == 'succeed']
    assert request['agent'] == 'pi'


def test_spawn_and_succeed_send_the_provider(monkeypatch, capsys):
    sent = []
    monkeypatch.setattr(cli, 'spawn_session', lambda data: sent.append(data) or {'name': 'boss-1', 'url': 'u'})
    monkeypatch.setattr('sys.argv', ['cli.py', 'devbox', 'spawn', '--provider', 'glm', '--model', 'z-ai/glm-5', '--prompt', 'go'])
    cli.main()
    assert (sent[0]['provider'], sent[0]['model']) == ('glm', 'z-ai/glm-5')
    seen, _ = run_succeed_cli(monkeypatch, capsys, '--provider', 'plan', status={'id': 'status', 'goal': 'g', 'state': '', 'next': ''})
    [(_, _, request)] = [s for s in seen if s[1] == 'succeed']
    assert request['provider'] == 'plan'


CANDIDATES = {'provider': 'or', 'environment': 'local', 'pick': 'acme/better', 'limits': {}, 'score_source': 'a public benchmark',
              'candidates': [{'id': 'acme/small', 'cost': 0.111, 'score': 46, 'context': None, 'worth': True, 'pick': False},
                             {'id': 'acme/better', 'cost': 0.222, 'score': 52.5, 'context': 200000, 'worth': True, 'pick': True}]}


def run_models_cli(monkeypatch, result, *argv):
    sent = []
    monkeypatch.setattr(cli, 'current_session', lambda explicit=None: {'session': 'pm'})
    monkeypatch.setattr(cli, 'invoke', lambda session, op, data: sent.append((session, op, data)) or result)
    monkeypatch.setattr('sys.argv', ['cli.py', 'devbox', 'models', *argv])
    cli.main()
    return sent


def test_models_lists_the_candidates_and_marks_the_pick(monkeypatch, capsys):
    assert run_models_cli(monkeypatch, CANDIDATES, '--provider', 'or') == [('pm', 'models', {'provider': 'or'})]
    lines = capsys.readouterr().out.splitlines()
    assert lines[1].split() == ['acme/small', '0.11', '46', '-'] and lines[2].split() == ['*', 'acme/better', '0.22', '52.5', '200.0k']
    assert 'a public benchmark' in lines[3]
    run_models_cli(monkeypatch, CANDIDATES, '--json')
    assert json.loads(capsys.readouterr().out) == CANDIDATES


def test_models_without_a_pick_says_why_and_exits_1(monkeypatch, capsys):
    with pytest.raises(SystemExit) as stop:
        run_models_cli(monkeypatch, {**CANDIDATES, 'pick': None, 'candidates': [], 'reason': 'timed out'})
    out, err = capsys.readouterr()
    assert (stop.value.code, out) == (1, '') and 'timed out' in err


def test_spawn_names_the_provider_model_on_stderr(monkeypatch, capsys):
    monkeypatch.setattr(cli, 'spawn_session', lambda data: {'name': 'kid', 'url': 'u', 'provider': 'or', 'model': 'acme/better'})
    monkeypatch.setattr('sys.argv', ['cli.py', 'devbox', 'spawn', '--provider', 'or', '--model', 'auto', '--prompt', 'go'])
    cli.main()
    assert capsys.readouterr() == ('kid\nu\n', 'devbox: model: acme/better on or\n')


def test_dotfiles_status_prints_what_the_page_shows(monkeypatch, capsys):
    asked = []
    info = {'text': '3 commits behind origin/main. 3 files have uncommitted changes.', 'files': ['zshrc', 'vimrc'],
            'file_count': 3, 'checked_at': 1700000000, 'running': None,
            'last': {'kind': 'sync', 'message': 'Pulled 2 commits. The installer failed (exit 1).'}}
    monkeypatch.setattr(cli, 'request', lambda path, data=None: asked.append(path) or info)
    monkeypatch.setattr('sys.argv', ['cli.py', 'devbox', 'dotfiles', 'status', '--refresh'])
    with pytest.raises(SystemExit) as exit_:
        cli.main()
    out = capsys.readouterr().out
    assert exit_.value.code == 0 and asked == ['/api/dotfiles?refresh=1']
    assert '3 commits behind' in out and '  vimrc\n  and 1 more\n' in out and 'Last checked 2023-11-1' in out
    assert 'Last sync: Pulled 2 commits. The installer failed (exit 1).' in out


def test_stats_lists_each_model_with_unknown_or_no_cost_instead_of_zero():
    tokens = {'input': 1200, 'output': 5, 'read': 0, 'write': 0}
    model = 'meta-llama/llama-3.3-70b-instruct'
    summary = {
        'sessions': {'total': 0, 'by_role': {}, 'by_agent': {}, 'prs_merged': 0,
                     'lifetime_seconds': {'p50': None, 'p90': None}},
        'cost': {'usd': 0, 'by_role': {}, 'per_merged_pr': None, 'by_family': {model: 0.4},
                 'tokens': {model: tokens, 'qwen3:32b': tokens}, 'unpriced': {model: 'unknown', 'qwen3:32b': 'none'}},
        'reliability': {'per_100_sessions': {}, 'counts': {}, 'tick': {'p50': None, 'p95': None, 'failures': 0, 'count': 0}},
    }
    lines = [line for line in cli.stats_lines({'since': 7, 'summary': summary}) if '1.2k in' in line]
    assert lines[0].split()[:2] == [model, 'unknown'] and lines[1].split()[:2] == ['qwen3:32b', '-']
    assert lines[0].index('1.2k') == lines[1].index('1.2k')


DOTFILES_STATUS = {'text': 'Behind by 2 commits.', 'files': ['.zshrc'], 'file_count': 3, 'checked_at': None,
                   'running': None, 'last': {'kind': 'sync', 'message': 'Pulled 1 commit.'}}
STATS_REPORT = {'install': 'this', 'since': 7, 'installs': [], 'summary': {
    'sessions': {'total': 4, 'by_role': {}, 'by_agent': {}, 'lifetime_seconds': {'p50': None, 'p90': None}, 'prs_merged': 1},
    'cost': {'usd': 2.0, 'by_role': {}, 'per_merged_pr': 2.0, 'tokens': {}, 'by_family': {}},
    'reliability': {'per_100_sessions': {}, 'counts': {}, 'tick': {'p50': None, 'p95': None, 'failures': 0, 'count': 0}}}}


def target_session(tmp_path, monkeypatch, answer, *argv):
    """`devbox ARGV` in session s1 of a workers pod; ANSWER is what the relay returns, or raises."""
    workers_pod(tmp_path, monkeypatch)
    seen = []

    def relay(operation, args):
        seen.append((operation, args))
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(remote, 'queue_request', relay)
    monkeypatch.setattr(cli, 'current_session', lambda explicit=None: {'session': 's1', 'pane': '1'})
    monkeypatch.setattr('sys.argv', ['cli.py', 'devbox', *argv])
    return seen


def run_main():
    """The exit status the script would have: it ignores what main() returns."""
    try:
        cli.main()
    except SystemExit as exc:
        return exc.code
    return 0


def test_dotfiles_status_on_a_target_is_relayed(state, tmp_path, monkeypatch, capsys):
    seen = target_session(tmp_path, monkeypatch, DOTFILES_STATUS, 'dotfiles', 'status', '--refresh')
    assert run_main() == 0
    assert seen == [('dotfiles-status', {'refresh': True})]
    assert capsys.readouterr().out.splitlines() == ['Behind by 2 commits.', '  .zshrc', '  and 2 more',
                                                    'Last sync: Pulled 1 commit.']


def test_stats_on_a_target_is_relayed(state, tmp_path, monkeypatch, capsys):
    seen = target_session(tmp_path, monkeypatch, STATS_REPORT, 'stats', '--since', '3', '--install', 'all')
    assert run_main() == 0
    assert seen == [('stats', {'since': 3, 'install': 'all', 'days': False})]
    assert 'Sessions      4' in capsys.readouterr().out


@pytest.mark.parametrize('argv', [('dotfiles', 'status'), ('stats',)])
def test_an_older_gateway_is_named_as_such(state, tmp_path, monkeypatch, capsys, argv):
    target_session(tmp_path, monkeypatch, RuntimeError('Unknown operation'), *argv)
    try:
        assert run_main() == 1
        message = capsys.readouterr().err
    except RuntimeError as exc:  # main() leaves it to the script's own handler
        message = str(exc)
    assert 'gateway is older' in message and argv[0] in message


@pytest.mark.parametrize('argv', [('update',), ('env', 'list'), ('env', 'bootstrap', 'mac'), ('telemetry',),
                                  ('telemetry', 'show'), ('telemetry', 'off'), ('stats', 'installs'),
                                  ('stats', 'add-install', 'mac')])
def test_gateway_only_commands_say_so_on_a_target(state, tmp_path, monkeypatch, capsys, argv):
    seen = target_session(tmp_path, monkeypatch, {}, *argv)
    monkeypatch.delenv('DEVBOX_SESSION', raising=False)
    monkeypatch.setattr(cli, 'request', lambda *a, **k: (_ for _ in ()).throw(AssertionError('asked a gateway')))
    assert run_main() == 1
    assert 'runs on the machine that hosts the gateway' in capsys.readouterr().err
    assert seen == []


@pytest.mark.parametrize('helper', [True, False])
def test_an_unreachable_gateway_only_calls_the_helper_missing_when_it_is(state, tmp_path, monkeypatch, helper):
    workers_pod(tmp_path, monkeypatch, helper=helper)
    with pytest.raises(RuntimeError) as raised:
        cli.request('/api/environments')
    assert ('no helper relay' in str(raised.value)) is not helper
