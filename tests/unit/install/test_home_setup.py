from pathlib import Path

import pytest

from devbox.install import home_setup
from devbox.install.home_setup import main, run_installer, setup
from devbox.store import settings_registry


@pytest.fixture(autouse=True)
def fake_passwd_home(tmp_path_factory, monkeypatch):
    pw = tmp_path_factory.mktemp('passwd-home')
    monkeypatch.setattr(home_setup, 'passwd_home', lambda: pw)
    return pw


def test_ssh_linked_from_passwd_home(tmp_path, fake_passwd_home):
    setup(tmp_path)
    link = fake_passwd_home / '.ssh'
    assert link.is_symlink() and link.readlink() == tmp_path / '.ssh'


def test_ssh_real_dir_untouched(tmp_path, fake_passwd_home):
    (fake_passwd_home / '.ssh').mkdir()
    (fake_passwd_home / '.ssh/config').write_text('mine\n')
    setup(tmp_path)
    assert not (fake_passwd_home / '.ssh').is_symlink()
    assert (fake_passwd_home / '.ssh/config').read_text() == 'mine\n'


def test_ssh_foreign_symlink_untouched(tmp_path, fake_passwd_home):
    (fake_passwd_home / '.ssh').symlink_to('/elsewhere')
    setup(tmp_path)
    assert (fake_passwd_home / '.ssh').readlink() == Path('/elsewhere')


def test_ssh_link_idempotent(tmp_path, fake_passwd_home):
    setup(tmp_path)
    setup(tmp_path)
    assert (fake_passwd_home / '.ssh').readlink() == tmp_path / '.ssh'


def test_ssh_noop_when_home_is_passwd_home(tmp_path, monkeypatch):
    monkeypatch.setattr(home_setup, 'passwd_home', lambda: tmp_path)
    setup(tmp_path)
    assert not (tmp_path / '.ssh').exists() and not (tmp_path / '.ssh').is_symlink()


def make_dotfiles(path, script='#!/bin/sh\nprintf "%s|%s\\n" "$PWD" "$*" > "$HOME/installer-ran"\n'):
    path.mkdir(parents=True)
    installer = path / 'install.sh'
    installer.write_text(script)
    installer.chmod(0o755)
    return installer


def run_main(monkeypatch, home, *argv):
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.setattr('sys.argv', ['devbox-setup-home', *argv])
    main()


def test_existing_home_is_preserved(tmp_path):
    rc = tmp_path / '.zshrc'
    rc.write_text('custom shell config\n')
    setup(tmp_path)
    assert rc.read_text() == 'custom shell config\n'


def test_seeded_shell_files_know_nothing_about_dotfiles(tmp_path):
    setup(tmp_path)
    for name in ('.zshrc', '.zshenv'):
        text = (tmp_path / name).read_text()
        assert 'dotfiles' not in text
        assert 'command claude' in text or name == '.zshenv'
    assert not (tmp_path / '.config/devbox/dotfiles-path').exists()


def test_no_dotfiles_runs_no_installer(tmp_path, monkeypatch):
    run_main(monkeypatch, tmp_path)
    assert (tmp_path / '.zshrc').is_file()
    assert not (tmp_path / 'installer-ran').exists()


def test_installer_runs_in_checkout_with_forwarded_args(tmp_path, monkeypatch):
    repo = tmp_path / 'dev/dotfiles'
    make_dotfiles(repo)
    run_main(monkeypatch, tmp_path, '--dotfiles', str(repo),
             '--dotfiles-arg=--no-roo', '--dotfiles-arg', 'plugins=a,b')
    assert (tmp_path / 'installer-ran').read_text() == f'{repo.resolve()}|--no-roo plugins=a,b\n'


@pytest.mark.parametrize('arg', ['--components=none', '--components=git,shell', '--no-roo-coder'])
def test_component_selection_reaches_installer_unchanged(tmp_path, monkeypatch, arg):
    """docs/install/work-machine.md: the dotfiles installer's --components and --no-NAME pass through as given."""
    repo = tmp_path / 'dev/dotfiles'
    make_dotfiles(repo)
    run_main(monkeypatch, tmp_path, '--dotfiles', str(repo), f'--dotfiles-arg={arg}')
    assert (tmp_path / 'installer-ran').read_text() == f'{repo.resolve()}|{arg}\n'


def test_custom_installer_path_is_relative_to_checkout(tmp_path, monkeypatch):
    repo = tmp_path / 'dotfiles'
    make_dotfiles(repo)
    (repo / 'scripts').mkdir()
    custom = repo / 'scripts/work.sh'
    custom.write_text('#!/bin/sh\ntouch "$HOME/custom-ran"\n')
    custom.chmod(0o755)
    run_main(monkeypatch, tmp_path, '--dotfiles', str(repo), '--dotfiles-installer', 'scripts/work.sh')
    assert (tmp_path / 'custom-ran').exists()
    assert not (tmp_path / 'installer-ran').exists()


def test_existing_shell_files_are_backed_up_before_installer(tmp_path, monkeypatch):
    repo = tmp_path / 'dotfiles'
    make_dotfiles(repo)
    (tmp_path / '.zshrc').write_text('custom shell config\n')
    run_main(monkeypatch, tmp_path, '--dotfiles', str(repo))
    assert next(tmp_path.glob('.zshrc.pre-devbox-*')).read_text() == 'custom shell config\n'


def test_installer_may_replace_shell_files_and_restart_keeps_them(tmp_path, monkeypatch):
    repo = tmp_path / 'dotfiles'
    make_dotfiles(repo, '#!/bin/sh\nprintf "mine\\n" > "$HOME/.zshrc"\n')
    run_main(monkeypatch, tmp_path, '--dotfiles', str(repo))
    run_main(monkeypatch, tmp_path)
    assert (tmp_path / '.zshrc').read_text() == 'mine\n'


def test_missing_installer_fails_before_touching_shell(tmp_path):
    rc = tmp_path / '.zshrc'
    rc.write_text('original\n')
    (tmp_path / 'empty').mkdir()
    with pytest.raises(ValueError, match='install.sh'):
        run_installer(tmp_path / 'empty', None, [])
    assert rc.read_text() == 'original\n'


def test_missing_checkout_fails(tmp_path):
    with pytest.raises(ValueError, match='not a directory'):
        run_installer(tmp_path / 'nope', None, [])


def test_failing_installer_raises(tmp_path):
    repo = tmp_path / 'dotfiles'
    make_dotfiles(repo, '#!/bin/sh\nexit 3\n')
    with pytest.raises(Exception):
        run_installer(repo, None, [])


def test_roo_coder_flag_is_deprecated_noop(tmp_path, monkeypatch, capsys):
    run_main(monkeypatch, tmp_path, '--roo-coder')
    assert 'deprecated' in capsys.readouterr().err


def test_devbox_has_no_dotfiles_layout_knowledge():
    source = Path(home_setup.__file__).read_text()
    assert 'zsh/zsh' not in source
    assert 'claude/mcp-servers' not in source
    assert not hasattr(home_setup, 'setup_roo')


def test_setup_enables_claude_remote_control_unless_user_chose(tmp_path, monkeypatch):
    import json
    monkeypatch.delenv('DEVBOX_CLAUDE_REMOTE_CONTROL', raising=False)
    setup(tmp_path)
    settings = tmp_path / '.claude/settings.json'
    data = json.loads(settings.read_text())
    assert data['remoteControlAtStartup'] is True
    assert data['enabledPlugins'] == {'devbox@devbox': True}
    settings.write_text('{"remoteControlAtStartup": false, "enabledPlugins": {"devbox@devbox": false}}')
    setup(tmp_path)
    data = json.loads(settings.read_text())
    assert data['remoteControlAtStartup'] is False
    assert data['enabledPlugins'] == {'devbox@devbox': False}


def test_setup_respects_disable_env(tmp_path, monkeypatch):
    import json
    monkeypatch.setenv('DEVBOX_CLAUDE_REMOTE_CONTROL', '0')
    setup(tmp_path)
    assert json.loads((tmp_path / '.claude/settings.json').read_text())['remoteControlAtStartup'] is False


def test_setup_leaves_symlinked_settings_alone(tmp_path, monkeypatch):
    monkeypatch.delenv('DEVBOX_CLAUDE_REMOTE_CONTROL', raising=False)
    target = tmp_path / 'dotfiles-settings.json'
    target.write_text('{"theme": "dark"}')
    (tmp_path / '.claude').mkdir()
    (tmp_path / '.claude/settings.json').symlink_to(target)
    setup(tmp_path)
    assert target.read_text() == '{"theme": "dark"}'
    assert not list(tmp_path.rglob('*.pre-devbox'))


def test_zshenv_puts_go_bin_on_path(tmp_path):
    setup(tmp_path)
    zshenv = (tmp_path / '.zshenv').read_text()
    assert '$HOME/go/bin' in zshenv and '$HOME/.local/bin' in zshenv  # user-installed tools (dotfiles)


@pytest.fixture
def outside_a_session(monkeypatch):
    monkeypatch.delenv('ZELLIJ_SESSION_NAME', raising=False)


def test_setup_records_the_checkout_for_the_dashboard(tmp_path, monkeypatch, outside_a_session):
    repo = tmp_path / 'dots'
    make_dotfiles(repo)
    run_main(monkeypatch, tmp_path, '--dotfiles', str(repo), '--dotfiles-arg=--no-roo', '--dotfiles-arg', 'a b')
    assert settings_registry.get('dotfiles.path') == str(repo)
    assert settings_registry.get('dotfiles.installer') == 'install.sh'
    assert settings_registry.get('dotfiles.installer_args') == "--no-roo 'a b'"


@pytest.mark.parametrize('variable', ['DEVBOX_SESSION', 'ZELLIJ_SESSION_NAME'])
def test_setup_in_a_session_records_nothing(tmp_path, monkeypatch, capsys, outside_a_session, variable):
    """An agent may be the caller there, and the checkout decides whose code a sync runs."""
    repo = tmp_path / 'dots'
    make_dotfiles(repo)
    monkeypatch.setenv(variable, 'one')
    run_main(monkeypatch, tmp_path, '--dotfiles', str(repo))
    assert settings_registry.get('dotfiles.path') == '' and 'Settings' in capsys.readouterr().out


def test_setup_keeps_another_checkout_and_a_failed_one_is_not_recorded(tmp_path, monkeypatch, outside_a_session):
    make_dotfiles(tmp_path / 'bad', '#!/bin/sh\nexit 3\n')
    with pytest.raises(Exception):
        run_main(monkeypatch, tmp_path, '--dotfiles', str(tmp_path / 'bad'))
    assert settings_registry.get('dotfiles.path') == ''
    settings_registry.update({'dotfiles.path': '~/mine'})
    make_dotfiles(tmp_path / 'other')
    run_main(monkeypatch, tmp_path, '--dotfiles', str(tmp_path / 'other'))
    assert settings_registry.get('dotfiles.path') == '~/mine'
