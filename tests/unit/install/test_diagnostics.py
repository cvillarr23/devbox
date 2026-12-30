import pytest
from devbox.install import diagnostics


@pytest.fixture(autouse=True)
def no_real_pi(monkeypatch):
    monkeypatch.setattr(diagnostics.pi_install, 'check', lambda env=None: {
        'installed': False, 'executable': '', 'version': '', 'supported': False,
        'extension': '', 'extension_version': 1, 'problem': 'Pi is not installed',
    })
    monkeypatch.setattr(diagnostics.pi_models, 'providers_report', lambda env=None: [])


@pytest.fixture
def linux(monkeypatch):
    monkeypatch.setattr(diagnostics.sys, 'platform', 'linux')


def test_confinement_reads_apparmor_label_and_seccomp_mode(monkeypatch, linux):
    files = {'/proc/self/attr/current': 'devbox-workspace (enforce)\n',
             '/proc/self/status': 'Name:\tpython3\nNoNewPrivs:\t1\nSeccomp:\t2\nSeccomp_filters:\t1\n'}
    monkeypatch.setattr(diagnostics, '_read', files.get)
    assert diagnostics.confinement() == {'apparmor': 'devbox-workspace (enforce)', 'seccomp': 2}


def test_confinement_tolerates_missing_proc_files(monkeypatch, linux):
    monkeypatch.setattr(diagnostics, '_read', lambda path: None)
    assert diagnostics.confinement() == {'apparmor': None, 'seccomp': None}


def test_unconfined_label_has_trailing_nul_stripped(monkeypatch, linux):
    files = {'/proc/self/attr/current': 'unconfined\x00', '/proc/self/status': 'Seccomp:\t0\n'}
    monkeypatch.setattr(diagnostics, '_read', files.get)
    assert diagnostics.confinement() == {'apparmor': 'unconfined', 'seccomp': 0}


def test_report_includes_platform_and_confinement(monkeypatch):
    monkeypatch.setattr(diagnostics.sys, 'platform', 'linux')
    monkeypatch.setattr(diagnostics.shutil, 'which', lambda name: None)
    report = diagnostics.report()
    assert report['platform']['machine']
    assert set(report['confinement']) == {'apparmor', 'seccomp'}


def test_report_includes_pi_state_without_credentials(monkeypatch):
    monkeypatch.setattr(diagnostics.sys, 'platform', 'linux')
    monkeypatch.setattr(diagnostics.shutil, 'which', lambda name: None)
    monkeypatch.setattr(diagnostics.pi_install, 'check', lambda env=None: {
        'installed': True, 'executable': '/usr/bin/pi', 'version': '1.12.0', 'supported': True,
        'extension': '/app/devbox/agents/pi_extension.js', 'extension_version': 1, 'problem': '',
    })
    monkeypatch.setattr(diagnostics.pi_models, 'providers_report', lambda env=None: [
        {'kind': 'openrouter', 'configured': True}, {'kind': 'claude_bridge', 'configured': False}])
    pi = diagnostics.report()['pi']
    assert pi['supported'] is True and pi['version'] == '1.12.0'
    assert pi['providers'] == [{'kind': 'openrouter', 'configured': True},
                               {'kind': 'claude_bridge', 'configured': False}]
    assert pi['process_detection'] is True
    assert 'tools' in diagnostics.report() and 'pi' in diagnostics.report()['tools']


def test_pi_process_detection_fails_without_an_executable(monkeypatch):
    monkeypatch.setattr(diagnostics.sys, 'platform', 'linux')
    monkeypatch.setattr(diagnostics.shutil, 'which', lambda name: None)
    assert diagnostics.report()['pi']['process_detection'] is False


def test_confinement_on_macos_names_seatbelt_not_linux_labels(monkeypatch):
    monkeypatch.setattr(diagnostics.sys, 'platform', 'darwin')
    monkeypatch.setattr(diagnostics, '_read', lambda path: (_ for _ in ()).throw(AssertionError(path)))
    assert diagnostics.confinement() == {'apparmor': None, 'seccomp': None, 'sandbox': 'seatbelt'}


def test_macos_hints_are_homebrew_and_chrome_is_the_app_bundle(monkeypatch, tmp_path):
    chrome = tmp_path / 'Google Chrome'
    chrome.write_text('#!/bin/sh\necho Google Chrome 140\n')
    chrome.chmod(0o755)
    monkeypatch.setattr(diagnostics.sys, 'platform', 'darwin')
    monkeypatch.setattr(diagnostics, 'MAC_CHROME', chrome)
    monkeypatch.setattr(diagnostics.shutil, 'which', lambda name: None)
    tools = diagnostics.report()['tools']
    assert tools['gh']['hint'] == 'brew install gh' and tools['zellij']['hint'] == 'brew install zellij'
    assert tools['google-chrome']['available'] and tools['google-chrome']['version'] == 'Google Chrome 140'


def test_report_lists_gh_with_hint_when_missing(monkeypatch):
    monkeypatch.setattr(diagnostics.sys, 'platform', 'linux')
    monkeypatch.setattr(diagnostics.shutil, 'which', lambda name: None)
    gh = diagnostics.report()['tools']['gh']
    assert gh['available'] is False
    assert 'GH_VERSION' in gh['hint']
    go = diagnostics.report()['tools']['go']
    assert go['available'] is False
    assert 'GO_VERSION' in go['hint']


def no_managed(monkeypatch, tmp_path):
    monkeypatch.setattr(diagnostics, 'MANAGED_SETTINGS', {a: tmp_path / 'none' / a for a in ('claude', 'codex')})


def test_agent_settings_states(tmp_path, monkeypatch):
    no_managed(monkeypatch, tmp_path)
    (tmp_path / '.claude').mkdir()
    (tmp_path / '.claude/settings.json').write_text('{"remoteControlAtStartup": true, "x": "devbox-status"}')
    settings = diagnostics.agent_settings(tmp_path)
    assert settings['claude']['state'] == 'ok' and settings['claude']['hooks'] is True
    assert settings['claude']['remote_control'] is True
    assert settings['claude']['claude_in_chrome'] is None
    assert settings['codex']['state'] == 'missing' and 'hint' in settings['codex']
    (tmp_path / '.claude.json').write_text('{"claudeInChromeDefaultEnabled": false}')
    assert diagnostics.agent_settings(tmp_path)['claude']['claude_in_chrome'] is False


def test_agent_settings_reports_symlink_without_hooks(tmp_path, monkeypatch):
    no_managed(monkeypatch, tmp_path)
    target = tmp_path / 'dots.json'
    target.write_text('{}')
    (tmp_path / '.claude').mkdir()
    (tmp_path / '.claude/settings.json').symlink_to(target)
    claude = diagnostics.agent_settings(tmp_path)['claude']
    assert claude['state'] == 'managed-link' and claude['hooks'] is False
    assert 'managed by' in claude['hint'] and claude['link_target'] == str(target.resolve())


class _Run:
    def __init__(self, code, out='', err=''):
        self.returncode, self.stdout, self.stderr = code, out, err


def test_codex_login_reads_status_without_starting_a_login(monkeypatch):
    calls = []
    monkeypatch.setattr(diagnostics, '_executable', lambda name: '/bin/codex')
    monkeypatch.setattr(diagnostics.subprocess, 'run', lambda argv, **kw: calls.append((argv, kw)) or _Run(0, 'Logged in using an API key\n'))
    assert diagnostics.codex_login() == {'checked': True, 'logged_in': True, 'detail': 'Logged in using an API key'}
    (argv, kw), = calls
    assert argv == ['/bin/codex', 'login', 'status'] and kw['stdin'] is diagnostics.subprocess.DEVNULL and kw['timeout'] == 5


def test_codex_login_not_logged_in_missing_or_hung(monkeypatch):
    monkeypatch.setattr(diagnostics, '_executable', lambda name: '/bin/codex')
    monkeypatch.setattr(diagnostics.subprocess, 'run', lambda argv, **kw: _Run(1, '', 'Not logged in\n'))
    assert diagnostics.codex_login() == {'checked': True, 'logged_in': False, 'detail': 'Not logged in'}

    def hang(argv, **kw):
        raise diagnostics.subprocess.TimeoutExpired(argv, 5)
    monkeypatch.setattr(diagnostics.subprocess, 'run', hang)
    assert diagnostics.codex_login()['checked'] is False
    monkeypatch.setattr(diagnostics, '_executable', lambda name: None)
    assert diagnostics.codex_login() == {'checked': False, 'logged_in': False, 'detail': 'codex not found'}


def test_report_has_codex_login_only_when_codex_is_installed(monkeypatch):
    monkeypatch.setattr(diagnostics.sys, 'platform', 'linux')
    monkeypatch.setattr(diagnostics.shutil, 'which', lambda name: None)
    assert diagnostics.report()['logins'] == {}
    monkeypatch.setattr(diagnostics.shutil, 'which', lambda name: '/bin/codex' if name == 'codex' else None)
    monkeypatch.setattr(diagnostics.subprocess, 'run', lambda argv, **kw: _Run(0, 'ok\n'))
    assert diagnostics.report()['logins'] == {'codex': {'checked': True, 'logged_in': True, 'detail': 'ok'}}
