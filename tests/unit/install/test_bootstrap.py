import json
import os
import subprocess
import sys

import pytest

from devbox.install.bootstrap import ROOT, SKILLS, claude_in_chrome_enabled, ensure_remote_control, install_hooks, install_mcp, plugin_base, remote_control_enabled


@pytest.mark.parametrize('value,expected', [(None, True), ('1', True), ('yes', True), ('0', False), ('false', False), ('OFF', False), (' no ', False)])
def test_remote_control_env(value, expected):
    env = {} if value is None else {'DEVBOX_CLAUDE_REMOTE_CONTROL': value}
    assert remote_control_enabled(env) is expected


def test_fresh_settings_get_key(tmp_path):
    path = tmp_path / '.claude/settings.json'
    ensure_remote_control(path, True)
    assert json.loads(path.read_text()) == {'remoteControlAtStartup': True}


def test_disabled_writes_false(tmp_path):
    path = tmp_path / 's.json'
    ensure_remote_control(path, False)
    assert json.loads(path.read_text())['remoteControlAtStartup'] is False


@pytest.mark.parametrize('existing', [True, False])
def test_existing_value_and_keys_are_kept(tmp_path, existing):
    path = tmp_path / 's.json'
    path.write_text(json.dumps({'remoteControlAtStartup': existing, 'theme': 'dark'}))
    ensure_remote_control(path, not existing)
    assert json.loads(path.read_text()) == {'remoteControlAtStartup': existing, 'theme': 'dark'}


def test_other_keys_kept_and_backup_made_once(tmp_path):
    path = tmp_path / 's.json'
    path.write_text('{"theme": "dark"}')
    ensure_remote_control(path, True)
    backup = tmp_path / 's.json.pre-devbox'
    assert json.loads(backup.read_text()) == {'theme': 'dark'}
    assert json.loads(path.read_text()) == {'theme': 'dark', 'remoteControlAtStartup': True}
    path.write_text('{"x": 1}')
    ensure_remote_control(path, True)
    assert json.loads(backup.read_text()) == {'theme': 'dark'}


def test_install_hooks_user_settings_only_with_flag(tmp_path):
    root = tmp_path / 'root'
    install_hooks(root, tmp_path / 'a')
    assert 'remoteControlAtStartup' not in json.loads((tmp_path / 'a/.claude/settings.json').read_text())
    install_hooks(root, tmp_path / 'b', remote_control=False)
    data = json.loads((tmp_path / 'b/.claude/settings.json').read_text())
    assert data['remoteControlAtStartup'] is False and 'hooks' in data


def _linked_home(tmp_path, name, content='{"theme": "dark"}'):
    repo = tmp_path / 'dotfiles'
    repo.mkdir()
    target = repo / name
    target.write_text(content)
    home = tmp_path / 'home'
    (home / f'.{"codex" if name == "hooks.json" else "claude"}').mkdir(parents=True)
    link = home / f'.{"codex" if name == "hooks.json" else "claude"}' / name
    link.symlink_to(target)
    return home, target


def _untouched(target, content):
    assert target.read_text() == content
    assert not list(target.parent.glob('*.pre-devbox'))


def test_symlinked_settings_are_not_written_through(tmp_path):
    home, claude = _linked_home(tmp_path, 'settings.json')
    codex_home = home / '.codex'
    codex_home.mkdir()
    codex = tmp_path / 'dotfiles/hooks.json'
    codex.write_text('{}')
    (codex_home / 'hooks.json').symlink_to(codex)
    notes = install_hooks(tmp_path / 'root', home, remote_control=True)
    _untouched(claude, '{"theme": "dark"}')
    _untouched(codex, '{}')
    assert not list((home / '.claude').glob('*.pre-devbox'))
    assert len(notes) == 2 and 'managed by' in notes[0]


def test_ensure_remote_control_skips_symlink(tmp_path):
    home, target = _linked_home(tmp_path, 'settings.json')
    ensure_remote_control(home / '.claude/settings.json', True)
    _untouched(target, '{"theme": "dark"}')


def test_symlinked_agent_dir_is_not_written_through(tmp_path):
    repo = tmp_path / 'dotfiles/claude'
    repo.mkdir(parents=True)
    home = tmp_path / 'home'
    home.mkdir()
    (home / '.claude').symlink_to(repo)
    install_hooks(tmp_path / 'root', home, remote_control=True)
    assert list(repo.iterdir()) == [repo / 'skills'] or not (repo / 'settings.json').exists()


def test_plain_files_still_get_hooks_and_no_notes(tmp_path):
    notes = install_hooks(tmp_path / 'root', tmp_path, remote_control=True)
    assert notes == []
    assert 'devbox-status' in (tmp_path / '.claude/settings.json').read_text()


def test_install_mcp_registers_both_agents(tmp_path):
    from devbox.install.bootstrap import install_mcp
    install_mcp(tmp_path / 'app', tmp_path)
    server = json.loads((tmp_path / '.claude.json').read_text())['mcpServers']['devbox']
    assert server['command'] == '/bin/sh' and server['args'] == [str(tmp_path / '.config/devbox/agent-entry'), 'mcp_server.py']
    codex = (tmp_path / '.codex/config.toml').read_text()
    assert '[mcp_servers.devbox]' in codex and '"DEVBOX_APP_DIR"' in codex


def test_install_mcp_keeps_existing_registrations(tmp_path):
    from devbox.install.bootstrap import install_mcp
    (tmp_path / '.claude.json').write_text(json.dumps({'theme': 'dark', 'mcpServers': {'other': {'command': 'x'}}}))
    (tmp_path / '.codex').mkdir()
    (tmp_path / '.codex/config.toml').write_text('model = "gpt"\n[mcp_servers.other]\ncommand = "y"\n')
    install_mcp(tmp_path / 'app', tmp_path)
    claude = json.loads((tmp_path / '.claude.json').read_text())
    assert claude['theme'] == 'dark' and claude['mcpServers']['other'] == {'command': 'x'} and 'devbox' in claude['mcpServers']
    codex = (tmp_path / '.codex/config.toml').read_text()
    assert codex.startswith('model = "gpt"\n[mcp_servers.other]\ncommand = "y"\n') and '[mcp_servers.devbox]' in codex
    assert json.loads((tmp_path / '.claude.json.pre-devbox').read_text())['theme'] == 'dark'


def test_install_mcp_keeps_user_devbox_entry_and_is_idempotent(tmp_path):
    from devbox.install.bootstrap import install_mcp
    (tmp_path / '.claude.json').write_text(json.dumps({'mcpServers': {'devbox': {'command': 'mine'}}}))
    (tmp_path / '.codex').mkdir()
    (tmp_path / '.codex/config.toml').write_text('[mcp_servers."devbox"]\ncommand = "mine"\n')
    install_mcp(tmp_path / 'app', tmp_path)
    assert json.loads((tmp_path / '.claude.json').read_text())['mcpServers']['devbox'] == {'command': 'mine'}
    assert (tmp_path / '.codex/config.toml').read_text() == '[mcp_servers."devbox"]\ncommand = "mine"\n'
    fresh = tmp_path / 'fresh'
    install_mcp(tmp_path / 'app', fresh)
    before = [(fresh / '.claude.json').read_text(), (fresh / '.codex/config.toml').read_text()]
    install_mcp(tmp_path / 'app', fresh)
    assert before == [(fresh / '.claude.json').read_text(), (fresh / '.codex/config.toml').read_text()]


def test_install_mcp_leaves_unparseable_claude_json(tmp_path):
    from devbox.install.bootstrap import install_mcp
    (tmp_path / '.claude.json').write_text('{broken')
    install_mcp(tmp_path / 'app', tmp_path)
    assert (tmp_path / '.claude.json').read_text() == '{broken'


def test_user_install_hooks_registers_mcp(tmp_path):
    install_hooks(tmp_path / 'app', tmp_path)
    assert 'devbox' in json.loads((tmp_path / '.claude.json').read_text())['mcpServers']
    assert '[mcp_servers.devbox]' in (tmp_path / '.codex/config.toml').read_text()


@pytest.mark.parametrize('name', ['.claude.json', '.codex/config.toml'])
def test_install_mcp_skips_symlinked_config(tmp_path, capsys, name):
    from devbox.install.bootstrap import install_mcp
    target = tmp_path / 'dotfiles/target'
    target.parent.mkdir()
    target.write_text('{}' if name.endswith('json') else '')
    link = tmp_path / 'home' / name
    link.parent.mkdir(parents=True)
    link.symlink_to(target)
    install_mcp(tmp_path / 'app', tmp_path / 'home')
    assert link.is_symlink() and target.read_text() == ('{}' if name.endswith('json') else '')
    assert str(link) in capsys.readouterr().err
    other = tmp_path / 'home' / ('.codex/config.toml' if name.endswith('json') else '.claude.json')
    assert other.exists() and not other.is_symlink()


def test_install_mcp_writes_atomically_and_keeps_mode(tmp_path):
    from devbox.install.bootstrap import install_mcp
    (tmp_path / '.claude.json').write_text('{"theme": "dark"}')
    (tmp_path / '.claude.json').chmod(0o600)
    install_mcp(tmp_path / 'app', tmp_path)
    assert (tmp_path / '.claude.json').stat().st_mode & 0o777 == 0o600
    assert sorted(p.name for p in tmp_path.iterdir() if 'tmp' in p.name) == []
    fresh = tmp_path / 'fresh'
    install_mcp(tmp_path / 'app', fresh)
    assert (fresh / '.claude.json').stat().st_mode & 0o777 == 0o600


# The marketplace and plugin names are a public interface (dotfiles#11): do not rename.
def test_marketplace_contract():
    from pathlib import Path
    repo = Path(__file__).resolve().parents[3]
    market = json.loads((repo / '.claude-plugin/marketplace.json').read_text())
    assert market['name'] == 'devbox'
    entry = market['plugins'][0]
    assert entry['name'] == 'devbox'
    plugin = repo / entry['source']
    assert json.loads((plugin / '.claude-plugin/plugin.json').read_text())['name'] == 'devbox'
    from devbox.install.bootstrap import SKILLS
    assert all((plugin / 'skills' / s / 'SKILL.md').is_file() for s in SKILLS)


def make_bundle(tmp_path):
    base = tmp_path / '.local/share/devbox'
    (base / '.claude-plugin').mkdir(parents=True)
    (base / 'devbox-status').write_text('')
    for s in ('devbox-notes', 'devbox-browser', 'devbox-spawn', 'devbox-msg'):
        (base / 'plugins/devbox/skills' / s).mkdir(parents=True)
    return base


def test_enable_plugin_keeps_user_choices(tmp_path):
    from devbox.install.bootstrap import enable_plugin
    path = tmp_path / 's.json'
    path.write_text(json.dumps({'enabledPlugins': {'devbox@devbox': False, 'x@y': True}, 'extraKnownMarketplaces': {'y': {}}}))
    assert enable_plugin(path, tmp_path / 'b')
    data = json.loads(path.read_text())
    assert data['enabledPlugins'] == {'devbox@devbox': False, 'x@y': True}
    assert data['extraKnownMarketplaces']['y'] == {}
    assert data['extraKnownMarketplaces']['devbox']['source']['path'] == str(tmp_path / 'b')
    assert (tmp_path / 's.json.pre-devbox').exists()


def test_enable_plugin_fresh_and_idempotent(tmp_path):
    from devbox.install.bootstrap import enable_plugin
    path = tmp_path / '.claude/settings.json'
    enable_plugin(path, tmp_path / 'b')
    first = path.read_text()
    enable_plugin(path, tmp_path / 'b')
    assert path.read_text() == first
    assert json.loads(first)['enabledPlugins'] == {'devbox@devbox': True}
    assert not (tmp_path / '.claude/settings.json.pre-devbox').exists()


def test_enable_plugin_skips_symlinked_settings(tmp_path):
    from devbox.install.bootstrap import enable_plugin
    real = tmp_path / 'dot/settings.json'
    real.parent.mkdir()
    real.write_text('{"a": 1}')
    link = tmp_path / '.claude/settings.json'
    link.parent.mkdir()
    link.symlink_to(real)
    assert enable_plugin(link, tmp_path / 'b') is False
    assert real.read_text() == '{"a": 1}'
    assert not list(tmp_path.rglob('*.pre-devbox'))


def test_codex_gets_every_plugin_skill():
    found = sorted(p.parent.name for p in (plugin_base(ROOT) / 'plugins/devbox/skills').glob('*/SKILL.md'))
    assert sorted(SKILLS) == found, 'a new skill goes in SKILLS in bootstrap.py'


def test_install_skills_replaces_only_owned_links(tmp_path):
    from devbox.install.bootstrap import install_skills
    base = make_bundle(tmp_path)
    home = tmp_path / 'home'
    codex, claude = home / '.codex/skills', home / '.claude/skills'
    codex.mkdir(parents=True)
    claude.mkdir(parents=True)
    (codex / 'devbox-notes').symlink_to('/opt/devbox/app/skills/devbox-notes')  # stale image link
    (codex / 'devbox-msg').mkdir()                                              # user's own dir
    foreign = tmp_path / 'mine/devbox-spawn'
    foreign.mkdir(parents=True)
    (codex / 'devbox-spawn').symlink_to(foreign)                                # foreign link
    (claude / 'devbox-browser').symlink_to(base / 'skills/devbox-browser')      # legacy owned
    (claude / 'devbox-msg').symlink_to(foreign)                                 # foreign
    install_skills(base, home)
    skills = base / 'plugins/devbox/skills'
    assert (codex / 'devbox-notes').resolve() == (skills / 'devbox-notes').resolve()
    assert (codex / 'devbox-browser').resolve() == (skills / 'devbox-browser').resolve()
    assert (codex / 'devbox-msg').is_dir() and not (codex / 'devbox-msg').is_symlink()
    assert (codex / 'devbox-spawn').resolve() == foreign.resolve()
    # plugin not installed yet: the owned Claude link is re-pointed, not removed
    assert (claude / 'devbox-browser').resolve() == (skills / 'devbox-browser').resolve()
    assert (claude / 'devbox-msg').resolve() == foreign.resolve()


def test_owned_claude_links_removed_once_plugin_installed(tmp_path):
    from devbox.install.bootstrap import install_skills
    base = make_bundle(tmp_path)
    home = tmp_path / 'home'
    claude = home / '.claude/skills'
    claude.mkdir(parents=True)
    (claude / 'devbox-msg').symlink_to('/opt/devbox/app/skills/devbox-msg')
    (home / '.claude/plugins').mkdir()
    (home / '.claude/plugins/installed_plugins.json').write_text(json.dumps({'version': 2, 'plugins': {'devbox@devbox': [{}]}}))
    install_skills(base, home)
    assert not (claude / 'devbox-msg').is_symlink()


@pytest.mark.parametrize('value,expected', [(None, True), ('1', True), ('0', False), ('off', False)])
def test_claude_in_chrome_env(value, expected):
    env = {} if value is None else {'DEVBOX_CLAUDE_IN_CHROME': value}
    assert claude_in_chrome_enabled(env) is expected


def test_install_mcp_enables_claude_in_chrome(tmp_path):
    install_mcp(tmp_path / 'app', tmp_path, chrome=True)
    content = json.loads((tmp_path / '.claude.json').read_text())
    assert content['claudeInChromeDefaultEnabled'] is True and content['hasCompletedClaudeInChromeOnboarding'] is True


@pytest.mark.parametrize('choice', [True, False])
def test_install_mcp_keeps_user_chrome_choice(tmp_path, choice):
    original = json.dumps({'mcpServers': {'devbox': {'command': 'mine'}}, 'claudeInChromeDefaultEnabled': choice})
    (tmp_path / '.claude.json').write_text(original)
    install_mcp(tmp_path / 'app', tmp_path, chrome=True)
    assert (tmp_path / '.claude.json').read_text() == original


def test_install_mcp_adds_chrome_to_existing_registration(tmp_path):
    (tmp_path / '.claude.json').write_text(json.dumps({'mcpServers': {'devbox': {'command': 'mine'}}}))
    install_mcp(tmp_path / 'app', tmp_path, chrome=True)
    content = json.loads((tmp_path / '.claude.json').read_text())
    assert content == {'mcpServers': {'devbox': {'command': 'mine'}}, 'claudeInChromeDefaultEnabled': True,
                       'hasCompletedClaudeInChromeOnboarding': True}


def test_install_mcp_chrome_opt_out_writes_nothing(tmp_path):
    install_mcp(tmp_path / 'app', tmp_path, chrome=False)
    assert 'claudeInChromeDefaultEnabled' not in json.loads((tmp_path / '.claude.json').read_text())


def test_install_hooks_passes_chrome_choice(tmp_path):
    install_hooks(tmp_path / 'root', tmp_path, remote_control=True, chrome=False)
    assert 'claudeInChromeDefaultEnabled' not in json.loads((tmp_path / '.claude.json').read_text())


def _own_account_home(tmp_path):
    """A home with the user's own Claude and Codex setup, as on a Mac target."""
    home = tmp_path / 'home'
    (home / '.claude').mkdir(parents=True)
    (home / '.codex').mkdir()
    (home / '.claude/settings.json').write_text(json.dumps({
        'permissions': {'allow': ['Bash(git status)']},
        'hooks': {'Stop': [{'hooks': [{'type': 'command', 'command': 'say done'}]}]},
        'enabledPlugins': {'mine@market': True},
        'extraKnownMarketplaces': {'market': {'source': {'source': 'github', 'repo': 'me/market'}}},
        'remoteControlAtStartup': False,
    }, indent=4))
    (home / '.claude.json').write_text(json.dumps({'mcpServers': {'jira': {'command': 'jira-mcp'}},
                                                   'claudeInChromeDefaultEnabled': False}))
    (home / '.codex/config.toml').write_text('model = "gpt"\n\n[mcp_servers.jira]\ncommand = "jira-mcp"\n')
    return home


def _snapshot(home):
    return {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in (
        home / '.claude/settings.json', home / '.claude.json', home / '.codex/config.toml', home / '.codex/hooks.json')}


def test_own_account_setup_survives_bootstrap(tmp_path):
    home = _own_account_home(tmp_path)
    install_hooks(make_bundle(tmp_path), home, remote_control=True, chrome=True, python='/opt/homebrew/bin/python3')
    settings = json.loads((home / '.claude/settings.json').read_text())
    assert settings['permissions'] == {'allow': ['Bash(git status)']}
    assert settings['hooks']['Stop'][0] == {'hooks': [{'type': 'command', 'command': 'say done'}]}
    entry = home / '.config/devbox/agent-entry'
    assert settings['hooks']['Stop'][1]['hooks'][0]['command'] == f'/bin/sh {entry} devbox-status hook --agent claude'
    assert '/opt/homebrew/bin/python3' in entry.read_text()
    assert settings['enabledPlugins'] == {'mine@market': True, 'devbox@devbox': True}
    assert settings['remoteControlAtStartup'] is False
    claude = json.loads((home / '.claude.json').read_text())
    assert claude['mcpServers']['jira'] == {'command': 'jira-mcp'} and claude['claudeInChromeDefaultEnabled'] is False
    assert claude['mcpServers']['devbox']['args'] == [str(entry), 'mcp_server.py']
    assert f'args = ["{entry}", "mcp_server.py"]' in (home / '.codex/config.toml').read_text()


def test_second_bootstrap_leaves_files_untouched(tmp_path):
    home = _own_account_home(tmp_path)
    base = make_bundle(tmp_path)
    install_hooks(base, home, remote_control=True, python='/opt/homebrew/bin/python3')
    before = _snapshot(home)
    install_hooks(base, home, remote_control=True, python='/opt/homebrew/bin/python3')
    assert _snapshot(home) == before


def test_bootstrap_refreshes_its_own_interpreter(tmp_path):
    home = _own_account_home(tmp_path)
    base = make_bundle(tmp_path)
    install_hooks(base, home)
    install_hooks(base, home, python='/opt/homebrew/bin/python3')
    assert "exec /opt/homebrew/bin/python3 " in (home / '.config/devbox/agent-entry').read_text()


def test_remove_restores_the_users_own_setup(tmp_path):
    from devbox.install.bootstrap import remove
    home = _own_account_home(tmp_path)
    original = {p: json.loads(p.read_text()) for p in (home / '.claude/settings.json', home / '.claude.json')}
    codex = (home / '.codex/config.toml').read_text()
    base = make_bundle(tmp_path)
    install_hooks(base, home, remote_control=True, chrome=True)
    (home / '.claude/skills').mkdir()
    (home / '.claude/skills/devbox-msg').symlink_to(base / 'plugins/devbox/skills/devbox-msg')
    remove(home, base)
    assert {p: json.loads(p.read_text()) for p in original} == original
    assert (home / '.codex/config.toml').read_text() == codex
    assert 'devbox-status' not in (home / '.codex/hooks.json').read_text()
    assert not list((home / '.codex/skills').iterdir()) and not list((home / '.claude/skills').iterdir())
    assert remove(home, base) == []
    assert not (home / '.config/devbox/agent-entry').exists() and not (home / '.config/devbox/installs.json').exists()


def test_remove_keeps_preferences_bootstrap_set(tmp_path):
    from devbox.install.bootstrap import remove
    home = tmp_path / 'home'
    base = make_bundle(tmp_path)
    install_hooks(base, home, remote_control=True, chrome=True)
    remove(home, base)
    assert json.loads((home / '.claude/settings.json').read_text()) == {'remoteControlAtStartup': True}
    assert json.loads((home / '.claude.json').read_text()) == {'mcpServers': {}, 'claudeInChromeDefaultEnabled': True,
                                                               'hasCompletedClaudeInChromeOnboarding': True}


@pytest.mark.parametrize('config,env,expected', [
    ({}, {}, ['1', '1']),
    ({'claude_remote_control': False, 'claude_in_chrome': False}, {}, ['0', '0']),
    ({'claude_in_chrome': True}, {'DEVBOX_CLAUDE_IN_CHROME': '0', 'DEVBOX_CLAUDE_REMOTE_CONTROL': '0'}, ['0', '1']),
])
def test_install_flags_prefer_the_environment(monkeypatch, config, env, expected):
    from devbox.install.bootstrap import install_flags
    for key in ('DEVBOX_CLAUDE_IN_CHROME', 'DEVBOX_CLAUDE_REMOTE_CONTROL'):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    assert install_flags(config) == expected


def _native_bundle(home):
    """A native install's app, as PREFIX/current/app with the plugin beside it."""
    base = home / 'Library/Application Support/devbox/current'
    (base / 'app').mkdir(parents=True)
    (base / 'app/devbox-status').write_text('')
    (base / '.claude-plugin').mkdir()
    for s in ('devbox-notes', 'devbox-browser', 'devbox-spawn', 'devbox-msg'):
        (base / 'plugins/devbox/skills' / s).mkdir(parents=True)
    return base / 'app'


def _install(name, home, helper, native):
    if name == 'native':
        install_hooks(native, home, python='/venv/bin/python3', kind='native')
    else:
        install_hooks(helper, home, python='/opt/homebrew/bin/python3', kind='helper')


def _devbox_hooks(home):
    hooks = json.loads((home / '.claude/settings.json').read_text())['hooks']
    return {event: [h['command'] for g in groups for h in g['hooks'] if 'devbox-status' in h['command']]
            for event, groups in hooks.items()}


@pytest.mark.parametrize('order', [('native', 'helper', 'native'), ('helper', 'native', 'helper')])
def test_installs_in_either_order_share_one_entry(tmp_path, order):
    from devbox.install.bootstrap import installs
    home = _own_account_home(tmp_path)
    helper, native = make_bundle(home), _native_bundle(home)
    for name in order:
        _install(name, home, helper, native)
    entry = home / '.config/devbox/agent-entry'
    assert set(installs(home)) == {str(helper), str(native)}
    assert all(commands == [f'/bin/sh {entry} devbox-status hook --agent claude']
               for commands in _devbox_hooks(home).values())
    assert json.loads((home / '.claude.json').read_text())['mcpServers']['devbox']['args'] == [str(entry), 'mcp_server.py']
    assert (home / '.codex/config.toml').read_text().count('[mcp_servers.devbox]') == 1
    # The native install is the default for sessions no gateway started, whichever ran last.
    assert entry.read_text().endswith(f"exec /venv/bin/python3 '{native}'/\"$tool\" \"$@\"\n")


@pytest.mark.parametrize('first,second', [('native', 'helper'), ('helper', 'native')])
def test_removing_one_install_leaves_the_other_working(tmp_path, first, second):
    from devbox.install.bootstrap import remove
    home = _own_account_home(tmp_path)
    original = {p: json.loads(p.read_text()) for p in (home / '.claude/settings.json', home / '.claude.json')}
    codex = (home / '.codex/config.toml').read_text()
    roots = {'helper': make_bundle(home), 'native': _native_bundle(home)}
    for name in ('native', 'helper'):
        _install(name, home, roots['helper'], roots['native'])
    remove(home, roots[first])
    entry = home / '.config/devbox/agent-entry'
    survivor = roots[second]
    assert all(commands == [f'/bin/sh {entry} devbox-status hook --agent claude']
               for commands in _devbox_hooks(home).values())
    assert 'devbox' in json.loads((home / '.claude.json').read_text())['mcpServers']
    assert '[mcp_servers.devbox]' in (home / '.codex/config.toml').read_text()
    assert str(survivor) in entry.read_text() and str(roots[first]) not in entry.read_text()
    marketplace = json.loads((home / '.claude/settings.json').read_text())['extraKnownMarketplaces']['devbox']
    assert marketplace['source']['path'] == str(plugin_base(survivor))
    assert {os.readlink(link) for link in (home / '.codex/skills').iterdir()} == {
        str(plugin_base(survivor) / 'plugins/devbox/skills' / link.name) for link in (home / '.codex/skills').iterdir()}
    remove(home, survivor)
    assert {p: json.loads(p.read_text()) for p in original} == original
    assert (home / '.codex/config.toml').read_text() == codex
    assert not entry.exists()


def test_agent_entry_runs_the_code_of_the_install_that_started_the_session(tmp_path):
    home = tmp_path / 'home'
    helper, native = make_bundle(tmp_path), _native_bundle(tmp_path)
    for root, name in ((helper, 'helper'), (native, 'native')):
        (root / 'devbox-status').write_text(f'import sys; print({name!r}, *sys.argv[1:])\n')
        install_hooks(root, home, python=sys.executable, kind=name)
    entry = home / '.config/devbox/agent-entry'
    env = {k: v for k, v in os.environ.items() if not k.startswith('DEVBOX_')}

    def run(**extra):
        return subprocess.run(['/bin/sh', str(entry), 'devbox-status', 'hook', '--agent', 'claude'],
                              env={**env, **extra}, capture_output=True, text=True, check=True).stdout

    assert run(DEVBOX_APP_DIR=str(helper), DEVBOX_PYTHON=sys.executable) == 'helper hook --agent claude\n'
    assert run() == 'native hook --agent claude\n'
    assert run(DEVBOX_APP_DIR=str(tmp_path / 'gone')) == 'native hook --agent claude\n'


def test_entries_an_older_install_wrote_move_to_the_shared_entry(tmp_path):
    home = _own_account_home(tmp_path)
    old = '/Users/me/Library/Application Support/devbox/current/app'
    settings = json.loads((home / '.claude/settings.json').read_text())
    settings['hooks']['Stop'].append({'hooks': [{'type': 'command', 'command': f"python3 '{old}/devbox-status' hook --agent claude"}]})
    (home / '.claude/settings.json').write_text(json.dumps(settings))
    claude = json.loads((home / '.claude.json').read_text())
    claude['mcpServers']['devbox'] = {'type': 'stdio', 'command': 'python3', 'args': [f'{old}/mcp_server.py'], 'env': {}}
    (home / '.claude.json').write_text(json.dumps(claude))
    (home / '.codex/config.toml').write_text(
        f'[mcp_servers.devbox]\ncommand = "python3"\nargs = ["{old}/mcp_server.py"]\n\n[mcp_servers.jira]\ncommand = "jira-mcp"\n')
    install_hooks(make_bundle(tmp_path), home)
    entry = home / '.config/devbox/agent-entry'
    assert _devbox_hooks(home)['Stop'] == [f'/bin/sh {entry} devbox-status hook --agent claude']
    assert json.loads((home / '.claude.json').read_text())['mcpServers']['devbox']['args'] == [str(entry), 'mcp_server.py']
    codex = (home / '.codex/config.toml').read_text()
    assert old not in codex and codex.count('[mcp_servers.devbox]') == 1
    assert codex.endswith('\n[mcp_servers.jira]\ncommand = "jira-mcp"\n')
