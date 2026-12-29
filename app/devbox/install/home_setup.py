"""Initialize a persistent shell home without importing host credentials."""
import argparse
import os
import pwd
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import time

from devbox.install.bootstrap import ROOT, enable_plugin, ensure_remote_control, install_mcp, install_skills, plugin_base, remote_control_enabled
from devbox.store import settings_registry

MARKER = '# Managed by devbox home setup\n'

ZSHRC = '''export ZSH="$HOME/.oh-my-zsh"
export ZSH_CACHE_DIR="$HOME/.cache/oh-my-zsh"
zstyle ':omz:update' mode disabled
ZSH_THEME=robbyrussell
plugins=(git)
source "$ZSH/oh-my-zsh.sh"
# Keep the image's npm Claude launcher working.
claude() { command claude "$@"; }
# Inside devbox, this command controls this instance rather than the host.
devbox() { command devbox "$@"; }
'''
ZSHENV = '''export SHELL=/bin/zsh
export PATH="/opt/devbox/bin:/opt/venv/bin:$HOME/.local/bin:$HOME/go/bin:$PATH"
'''


def write_config(path, content):
    """Write a managed file; refresh our own earlier copy, never a user's file."""
    if path.exists() or path.is_symlink():
        if not (path.is_file() and path.read_text().startswith(MARKER)):
            return
    path.write_text(MARKER + content)


def passwd_home():
    return Path(pwd.getpwuid(os.getuid()).pw_dir)


def link_ssh(home, pw_home):
    """OpenSSH reads ~/.ssh from the passwd home, not $HOME; point it at $HOME/.ssh.

    Never replaces a real directory or a symlink that points elsewhere.
    """
    if pw_home == home or not pw_home.is_dir():
        return
    link = pw_home / '.ssh'
    if link.is_symlink() or link.exists():
        return
    try:
        link.symlink_to(home / '.ssh')
    except OSError as exc:
        print(f'warning: could not link {link}: {exc}', file=sys.stderr)


def setup(home, omz=Path('/opt/oh-my-zsh')):
    """Seed a dotfiles-agnostic shell home; never reads any dotfiles checkout."""
    home.mkdir(parents=True, exist_ok=True)
    (home / '.cache/oh-my-zsh').mkdir(parents=True, exist_ok=True)
    omz_link = home / '.oh-my-zsh'
    if not omz_link.exists() and not omz_link.is_symlink():
        omz_link.symlink_to(omz)
    write_config(home / '.zshrc', ZSHRC)
    write_config(home / '.zshenv', ZSHENV)
    ensure_remote_control(home / '.claude/settings.json', remote_control_enabled())
    install_mcp(ROOT, home)
    enable_plugin(home / '.claude/settings.json', plugin_base(ROOT))
    install_skills(ROOT, home)
    link_ssh(home, passwd_home())


def resolve_installer(checkout, installer):
    """Return the executable to run, failing before any shell file is touched."""
    checkout = Path(checkout).resolve()
    if not checkout.is_dir():
        raise ValueError(f'Dotfiles path is not a directory: {checkout}')
    script = checkout / (installer or 'install.sh')
    if not script.is_file() or not os.access(script, os.X_OK):
        raise ValueError(f'Dotfiles installer not found or not executable: {script} (expected install.sh)')
    return checkout, script


def backup_shell_files(home):
    """Copy user-owned shell files aside, since the installer may replace them."""
    for name in ('.zshrc', '.zshenv'):
        path = home / name
        if not path.is_file() or path.read_text().startswith(MARKER):
            continue
        text = path.read_text()
        if any(b.read_text() == text for b in home.glob(f'{name}.pre-devbox-*')):
            continue
        shutil.copy2(path, path.with_name(f'{name}.pre-devbox-{time.time_ns()}'))


def run_installer(checkout, installer, args):
    """Hand off to the checkout's own installer as the current user."""
    checkout, script = resolve_installer(checkout, installer)
    subprocess.run([str(script), *args], cwd=checkout, check=True)


def record_dotfiles(checkout, installer, args, env=None):
    """Save the checkout in the dotfiles settings, so the dashboard can show whether it is up to date.

    Never inside a session: an agent may be the caller there, and the path is the user's choice, since a sync
    runs code from it. A different checkout already set stays.
    """
    env = os.environ if env is None else env
    checkout = Path(checkout).resolve()
    if env.get('DEVBOX_SESSION') or env.get('ZELLIJ_SESSION_NAME'):
        print(f'To see whether {checkout} is up to date, set it in Settings > System > Dotfiles.')
        return
    current = settings_registry.get('dotfiles.path', env)
    if current and Path(current).expanduser().resolve() != checkout:
        print(f'Settings > System > Dotfiles keeps following {current}; change it there to follow {checkout}.')
        return
    try:
        settings_registry.update({'dotfiles.path': str(checkout), 'dotfiles.installer': installer or None,
                                  'dotfiles.installer_args': shlex.join(args) or None}, env)
    except (OSError, ValueError) as exc:
        print(f'warning: the dotfiles settings were not saved: {exc}', file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dotfiles', help='Checkout whose own installer is run after shell seeding')
    parser.add_argument('--dotfiles-installer', help='Installer path relative to the checkout (default: install.sh)')
    parser.add_argument('--dotfiles-arg', action='append', default=[], metavar='ARG',
                        help='Argument forwarded to the installer; repeatable')
    parser.add_argument('--roo-coder', action='store_true', help='Deprecated no-op; the dotfiles installer handles Roo Coder')
    args = parser.parse_args()
    if args.roo_coder:
        print('warning: --roo-coder is deprecated and does nothing; '
              'the dotfiles installer installs Roo Coder. It will be removed in the next release.',
              file=sys.stderr)
    if args.dotfiles:
        resolve_installer(args.dotfiles, args.dotfiles_installer)
    home = Path.home()
    setup(home)
    if args.dotfiles:
        backup_shell_files(home)
        run_installer(args.dotfiles, args.dotfiles_installer, args.dotfiles_arg)
        record_dotfiles(args.dotfiles, args.dotfiles_installer, args.dotfiles_arg)


if __name__ == '__main__':
    main()
