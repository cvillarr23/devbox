"""native_install: the Python half of scripts/install-macos.sh, run against a fake home."""
import json
import os
import plistlib
import shlex
import subprocess
from pathlib import Path

import pytest

from devbox.install import native_install

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def mac(tmp_path):
    """A prefix whose current/ points at this checkout, as install-macos.sh --from-checkout leaves it,
    and a home holding the user's own hook and MCP server."""
    home = tmp_path / 'Users/me'
    prefix = home / 'Library/Application Support/devbox'
    (prefix / 'releases').mkdir(parents=True)
    os.symlink(ROOT, prefix / 'releases/checkout')
    os.symlink('releases/checkout', prefix / 'current')
    (home / '.claude').mkdir(parents=True)
    (home / '.claude/settings.json').write_text(json.dumps(
        {'hooks': {'Stop': [{'hooks': [{'type': 'command', 'command': 'say done'}]}]}, 'permissions': {'allow': ['Bash(ls)']}}))
    (home / '.claude.json').write_text(json.dumps({'mcpServers': {'mine': {'command': 'mine'}}, 'numStartups': 3}))
    return native_install.Layout(prefix, home)


def run_install(layout, **kw):
    native_install.install(layout, 7680, layout.home / 'src', '/opt/homebrew/bin:/usr/bin', **kw)


def test_install_merges_devbox_into_the_users_own_settings(mac):
    run_install(mac)
    settings = json.loads((mac.home / '.claude/settings.json').read_text())
    stop = [h['command'] for g in settings['hooks']['Stop'] for h in g['hooks']]
    assert stop[0] == 'say done' and 'devbox-status' in stop[1]
    entry = mac.home / '.config/devbox/agent-entry'
    assert stop[1] == f'/bin/sh {shlex.quote(str(entry))} devbox-status hook --agent claude'
    assert str(mac.python) in entry.read_text() and 'current/app' in entry.read_text()
    assert settings['permissions'] == {'allow': ['Bash(ls)']}
    claude = json.loads((mac.home / '.claude.json').read_text())
    assert claude['mcpServers']['mine'] == {'command': 'mine'} and claude['numStartups'] == 3
    assert claude['mcpServers']['devbox']['args'] == [str(entry), 'mcp_server.py']


def test_install_backs_up_settings_and_a_second_run_changes_nothing(mac):
    before = (mac.home / '.claude/settings.json').read_text()
    run_install(mac)
    backups = list(mac.backups.iterdir())
    assert len(backups) == 1 and (backups[0] / '.claude/settings.json').read_text() == before
    first = {p: p.read_bytes() for p in (mac.home / '.claude/settings.json', mac.home / '.claude.json')}
    run_install(mac)
    assert {p: p.read_bytes() for p in first} == first


def test_backups_keep_only_the_newest_sets(mac):
    for i in range(native_install.KEEP_BACKUPS + 2):
        native_install.back_up(mac, f'2026010{i}')
    assert sorted(p.name for p in mac.backups.iterdir())[0] == '20260102'
    assert len(list(mac.backups.iterdir())) == native_install.KEEP_BACKUPS


def test_shims_find_the_native_gateway_and_never_relay(mac):
    run_install(mac)
    text = (mac.bin / 'devbox-msg').read_text()
    assert 'export DEVBOX_NATIVE=1' in text and 'DEVBOX_SOCKET=' in text
    assert "'" + str(mac.app / 'cli.py') + "' devbox-msg" in text
    assert os.readlink(mac.local_bin / 'devbox') == str(mac.bin / 'devbox')
    assert 'devbox-managed-pi-wrapper' in (mac.bin / 'pi').read_text()


def test_shims_run_the_cli(mac):
    native_install.write_shims(mac, '')
    mac.python.parent.mkdir(parents=True)
    mac.python.symlink_to(Path(os.sys.executable))
    out = subprocess.run([mac.bin / 'devbox', '--help'], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr


def test_a_users_own_file_on_path_is_left_alone(mac):
    mac.local_bin.mkdir(parents=True)
    (mac.local_bin / 'devbox').write_text('#!/bin/sh\necho mine\n')
    run_install(mac)
    assert (mac.local_bin / 'devbox').read_text() == '#!/bin/sh\necho mine\n'
    native_install.uninstall(mac)
    assert (mac.local_bin / 'devbox').read_text() == '#!/bin/sh\necho mine\n'


def test_codex_shim_wraps_the_real_codex_not_itself(mac, tmp_path):
    real = tmp_path / 'brew'
    real.mkdir()
    (real / 'codex').write_text('#!/bin/sh\n')
    (real / 'codex').chmod(0o755)
    native_install.write_shims(mac, f'{mac.bin}:{real}')
    native_install.write_shims(mac, f'{mac.bin}:{real}')
    assert str(real / 'codex') in (mac.bin / 'codex').read_text()


def test_launch_agent_binds_loopback_and_finds_homebrew_and_the_login_path(mac):
    run_install(mac)
    agent = plistlib.loads(mac.plist.read_bytes())
    env = agent['EnvironmentVariables']
    assert agent['Label'] == native_install.LABEL and agent['KeepAlive'] and agent['RunAtLoad']
    assert agent['ProgramArguments'] == [str(mac.python), str(mac.app / 'server.py')]
    assert env['DEVBOX_BIND_HOST'] == '127.0.0.1' and env['DEVBOX_BROWSER_PANEL'] == '0'
    assert env['DEVBOX_STATE_DIR'] == str(mac.data) and env['DEVBOX_WORKSPACE'] == str(mac.home / 'src')
    path = env['PATH'].split(':')
    assert path[:2] == [str(mac.bin), str(mac.local_bin)] and '/opt/homebrew/bin' in path
    assert path.count('/usr/bin') == 1
    assert agent['StandardOutPath'].startswith(str(mac.home / 'Library/Logs/devbox'))


def test_uninstall_leaves_the_users_setup_as_it_was(mac):
    settings = (mac.home / '.claude/settings.json').read_text()
    claude = json.loads((mac.home / '.claude.json').read_text())
    run_install(mac, remote_control=None, chrome=False)
    assert (mac.home / '.codex/skills/devbox-msg').is_symlink()
    native_install.uninstall(mac)
    assert json.loads((mac.home / '.claude/settings.json').read_text()) == json.loads(settings)
    assert json.loads((mac.home / '.claude.json').read_text()) == claude
    assert not (mac.home / '.codex/skills/devbox-msg').is_symlink()
    assert not (mac.local_bin / 'devbox').exists() and not mac.plist.exists()


def test_a_helper_session_reaches_its_own_cli_through_the_native_shim(mac, tmp_path):
    native_install.write_shims(mac, '')
    helper = tmp_path / 'helper-bin'
    helper.mkdir()
    (helper / 'devbox-msg').write_text('#!/bin/sh\necho helper "$@"\n')
    (helper / 'devbox-msg').chmod(0o755)
    env = {'PATH': os.environ['PATH'], 'DEVBOX_BIN_DIR': str(helper)}
    out = subprocess.run([mac.bin / 'devbox-msg', 'who'], env=env, capture_output=True, text=True)
    assert out.stdout == 'helper who\n'


def test_uninstall_keeps_a_helper_on_the_same_account(mac):
    """The Docker gateway's SSH helper and the native install on one Mac account."""
    from devbox.install import bootstrap
    settings = json.loads((mac.home / '.claude/settings.json').read_text())
    helper = mac.home / '.local/share/devbox'
    (helper / '.claude-plugin').mkdir(parents=True)
    (helper / 'devbox-status').write_text('')
    for skill in bootstrap.SKILLS:
        (helper / 'plugins/devbox/skills' / skill).mkdir(parents=True)
    bootstrap.install_hooks(helper, mac.home, python='/opt/homebrew/bin/python3', kind='helper')
    run_install(mac, remote_control=None)
    native_install.uninstall(mac)
    entry = mac.home / '.config/devbox/agent-entry'
    after = json.loads((mac.home / '.claude/settings.json').read_text())
    assert any('agent-entry devbox-status' in h['command'] for g in after['hooks']['Stop'] for h in g['hooks'])
    assert 'devbox' in json.loads((mac.home / '.claude.json').read_text())['mcpServers']
    assert str(helper) in entry.read_text() and str(mac.app) not in entry.read_text()
    bootstrap.remove(mac.home, helper)
    assert json.loads((mac.home / '.claude/settings.json').read_text()) == settings


def test_sessions_get_the_native_shims_that_outlive_an_upgrade(mac, monkeypatch):
    from devbox.runtime import spawn
    monkeypatch.setenv('DEVBOX_BIN_DIR', str(mac.bin))
    assert spawn.bin_dir() == mac.bin and spawn.devbox_open() == str(mac.bin / 'devbox-open')


def test_a_locked_launch_agents_folder_stops_before_touching_claude(mac):
    before = (mac.home / '.claude/settings.json').read_text()
    mac.plist.parent.mkdir(parents=True)
    mac.plist.parent.chmod(0o555)
    try:
        with pytest.raises(SystemExit, match='cannot write'):
            run_install(mac)
    finally:
        mac.plist.parent.chmod(0o755)
    assert (mac.home / '.claude/settings.json').read_text() == before and not mac.backups.exists()


def test_launch_agent_keeps_logins_and_trusts_caddy_only_with_a_hostname(mac):
    env = native_install.launch_agent(mac, 7680, mac.home, '')['EnvironmentVariables']
    assert 'DEVBOX_TRUST_PROXY' not in env and 'DEVBOX_PUBLIC_URL' not in env
    # logins and the open target are registry defaults on native, so the Settings page can change them
    assert env['DEVBOX_NATIVE'] == '1' and 'DEVBOX_LOGIN_DAYS' not in env and 'DEVBOX_OPEN_TARGET' not in env
    env = native_install.launch_agent(mac, 7680, mac.home, '', 'https://devbox.mac')['EnvironmentVariables']
    assert env['DEVBOX_PUBLIC_URL'] == 'https://devbox.mac' and env['DEVBOX_TRUST_PROXY'] == '1'


def test_launch_agent_remembers_the_install_flags_for_an_upgrade(mac):
    assert 'DEVBOX_INSTALL_FLAGS' not in native_install.launch_agent(mac, 7680, mac.home, '')['EnvironmentVariables']
    env = native_install.launch_agent(mac, 7680, mac.home, '', install_flags=['--no-remote-control', '--no-chrome'])
    assert env['EnvironmentVariables']['DEVBOX_INSTALL_FLAGS'] == '--no-remote-control --no-chrome'


def test_a_prefix_with_a_too_long_socket_path_is_refused(tmp_path):
    long = native_install.Layout(tmp_path / ('x' * 100), tmp_path)
    with pytest.raises(SystemExit, match='control socket path .* bytes'):
        native_install.check_socket_path(long)
    native_install.check_socket_path(native_install.Layout('/Users/me/Library/Application Support/devbox', tmp_path))
