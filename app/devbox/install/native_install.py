#!/usr/bin/env python3
"""Native macOS install: CLI shims, user hooks and the launchd agent for a gateway run as the user.

scripts/install-macos.sh unpacks a release under PREFIX/releases, points PREFIX/current at it,
builds PREFIX/venv and then calls this file. Everything here addresses PREFIX/current, never a
release directory, so an upgrade only moves that link and ~/.claude is not rewritten.
"""
import argparse
import os
import plistlib
import shlex
import shutil
import sys
import time
from pathlib import Path

from devbox.install import bootstrap

LABEL = 'io.github.cvillarr23.devbox'
CLIS = ('devbox', 'devbox-msg', 'devbox-notes', 'devbox-open', 'devbox-session')
BACKED_UP = ('.claude.json', '.claude/settings.json', '.codex/config.toml', '.codex/hooks.json')
KEEP_BACKUPS = 5
MAX_SOCKET_PATH = 103  # macOS sun_path is 104 bytes including the NUL


class Layout:
    """Paths under the install prefix, ~/Library/Application Support/devbox by default."""

    def __init__(self, prefix, home=None):
        self.prefix = Path(prefix)
        self.home = Path(home) if home else Path.home()
        self.app = self.prefix / 'current/app'
        self.bin = self.prefix / 'bin'
        self.python = self.prefix / 'venv/bin/python3'
        self.data = self.prefix / 'data'
        self.socket = self.prefix / 'control.sock'
        self.backups = self.prefix / 'backups'
        self.local_bin = self.home / '.local/bin'
        self.logs = self.home / 'Library/Logs/devbox'
        self.plist = self.home / f'Library/LaunchAgents/{LABEL}.plist'
        self.environments = self.home / '.config/devbox/environments.yaml'


def cli_env(layout):
    """What every devbox process on this Mac needs to find the native gateway.

    DEVBOX_APP_DIR and DEVBOX_PYTHON tell the shared agent entry that the native install
    started a session, when an SSH helper on the same account also has hooks installed.
    """
    return {'DEVBOX_NATIVE': '1', 'DEVBOX_STATE_DIR': str(layout.data), 'DEVBOX_SOCKET': str(layout.socket),
            'DEVBOX_BIN_DIR': str(layout.bin), 'DEVBOX_APP_DIR': str(layout.app), 'DEVBOX_PYTHON': str(layout.python)}


def _write_script(path, text):
    path.write_text(text)
    path.chmod(0o755)


def _real_codex(layout, path):
    """The codex on PATH that is not devbox's own shim."""
    search = os.pathsep.join(p for p in path.split(os.pathsep) if p and Path(p).expanduser() != layout.bin)
    return shutil.which('codex', path=search)


def write_shims(layout, path):
    """CLI wrappers in PREFIX/bin; sessions get the same directory on PATH (DEVBOX_BIN_DIR)."""
    layout.bin.mkdir(parents=True, exist_ok=True)
    exports = ''.join(f'export {k}={shlex.quote(v)}\n' for k, v in cli_env(layout).items())
    for name in CLIS:
        _write_script(layout.bin / name, '#!/bin/sh\n' + _hand_off(layout, name) + exports + 'exec ' + shlex.join(
            [str(layout.python), str(layout.app / 'cli.py'), name]) + ' "$@"\n')
    codex = _real_codex(layout, path)
    if codex:
        # devbox tracks a codex session by its own process, which the shared daemon would hide.
        exe = shlex.quote(codex)
        _write_script(layout.bin / 'codex', '#!/bin/sh\nfor arg in "$@"; do\n'
                      f'  if [ "$arg" = --no-daemon ]; then exec {exe} "$@"; fi\ndone\nexec {exe} --no-daemon "$@"\n')
    pi = layout.app.parent / 'bin/pi'
    if pi.is_file():
        target = layout.bin / 'pi'
        if target.is_symlink():
            target.unlink()
        _write_script(target, pi.read_text())


def _hand_off(layout, name):
    """Shell lines running the CLI of the gateway that started this session, when that is not this one.

    ~/.local/bin links to these shims, so a session an SSH helper started on this account
    could reach them; it must talk to its own gateway.
    """
    own = shlex.quote(str(layout.bin))
    return (f'if [ -n "${{DEVBOX_BIN_DIR:-}}" ] && [ "$DEVBOX_BIN_DIR" != {own} ] && [ -x "$DEVBOX_BIN_DIR/{name}" ]; then\n'
            f'  exec "$DEVBOX_BIN_DIR/{name}" "$@"\nfi\n')


def _ours(link, layout):
    return link.is_symlink() and Path(os.readlink(link)).parent == layout.bin


def link_clis(layout):
    """Link the CLIs into ~/.local/bin; a file there that is not ours is left alone."""
    layout.local_bin.mkdir(parents=True, exist_ok=True)
    skipped = []
    for name in CLIS:
        link = layout.local_bin / name
        if _ours(link, layout):
            link.unlink()
        if link.exists() or link.is_symlink():
            skipped.append(str(link))
            continue
        link.symlink_to(layout.bin / name)
    return skipped


def unlink_clis(layout):
    for name in CLIS:
        link = layout.local_bin / name
        if _ours(link, layout):
            link.unlink()


def back_up(layout, stamp=None):
    """Copy the agent config files bootstrap may edit, keeping the newest few sets."""
    present = [rel for rel in BACKED_UP if (layout.home / rel).is_file()]
    if not present:
        return None
    target = layout.backups / (stamp or time.strftime('%Y%m%d-%H%M%S'))
    for rel in present:
        (target / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(layout.home / rel, target / rel)
    for old in sorted(p for p in layout.backups.iterdir() if p.is_dir())[:-KEEP_BACKUPS]:
        shutil.rmtree(old)
    return target


def _path_entries(login_path, layout):
    """The gateway's PATH: devbox's shims, Homebrew, then the user's login PATH, deduplicated."""
    entries = [str(layout.bin), str(layout.local_bin), '/opt/homebrew/bin', '/opt/homebrew/sbin',
               *login_path.split(os.pathsep), '/usr/bin', '/bin', '/usr/sbin', '/sbin']
    return os.pathsep.join(dict.fromkeys(e for e in entries if e))


def launch_agent(layout, port, workspace, login_path, public_url='', install_flags=()):
    """The LaunchAgent plist: start at login, restart on a crash, log to ~/Library/Logs/devbox.

    Ending the job ends its process group, the ttyd terminals; Zellij servers run in their
    own session, so agents keep running across an upgrade or restart and are reattached.
    """
    env = {**cli_env(layout), 'PATH': _path_entries(login_path, layout), 'HOME': str(layout.home),
           'DEVBOX_BIND_HOST': '127.0.0.1', 'DEVBOX_PORT': str(port), 'DEVBOX_WORKSPACE': str(workspace),
           'DEVBOX_ENVIRONMENTS': str(layout.environments), 'DEVBOX_BROWSER_PANEL': '0',
           'BROWSER': str(layout.bin / 'devbox-open'),
           'SHELL': os.environ.get('SHELL') or '/bin/zsh', 'LANG': os.environ.get('LANG') or 'en_US.UTF-8'}
    if public_url:
        # Caddy ends TLS for the friendly hostname and sends X-Forwarded-Proto, so the cookie is Secure there.
        env.update(DEVBOX_PUBLIC_URL=public_url, DEVBOX_TRUST_PROXY='1')
    if install_flags:
        # install-macos.sh reads them back, so an upgrade or auto-update keeps --no-remote-control and --no-chrome.
        env['DEVBOX_INSTALL_FLAGS'] = ' '.join(install_flags)
    return {'Label': LABEL, 'ProgramArguments': [str(layout.python), str(layout.app / 'server.py')],
            'EnvironmentVariables': env, 'WorkingDirectory': str(layout.home), 'RunAtLoad': True,
            'KeepAlive': True, 'ThrottleInterval': 5, 'ProcessType': 'Interactive',
            'StandardOutPath': str(layout.logs / 'gateway.log'), 'StandardErrorPath': str(layout.logs / 'gateway.log')}


def write_launch_agent(layout, port, workspace, login_path, public_url='', install_flags=()):
    layout.logs.mkdir(parents=True, exist_ok=True)
    layout.plist.parent.mkdir(parents=True, exist_ok=True)
    layout.plist.write_bytes(plistlib.dumps(launch_agent(layout, port, workspace, login_path, public_url,
                                                                 install_flags)))


def _check_launch_agents(layout):
    """Fail before anything in ~/.claude changes when launchd's folder can't take the plist.

    A root-owned ~/Library/LaunchAgents (left by an installer run with sudo) or one an MDM
    profile locks would otherwise stop the install half-way, hooks in and no gateway.
    """
    folder = layout.plist.parent
    folder.mkdir(parents=True, exist_ok=True)
    blocked = folder if not os.access(folder, os.W_OK) else layout.plist if (
        layout.plist.exists() and not os.access(layout.plist, os.W_OK)) else None
    if blocked:
        owner = blocked.owner() if hasattr(blocked, 'owner') else '?'
        # The folder only: plists other installers left there stay theirs, and launchd accepts root-owned ones.
        raise SystemExit(f'install-macos: cannot write {blocked} (owner {owner}). If it is root-owned, run: '
                         f'sudo chown "$(id -un)" {shlex.quote(str(blocked))}  and install again.')


def check_socket_path(layout):
    """Refuse a prefix whose control socket the kernel could not bind."""
    length = len(os.fsencode(layout.socket))
    if length > MAX_SOCKET_PATH:
        raise SystemExit(f'install-macos: the control socket path {layout.socket} is {length} bytes; macOS allows '
                         f'{MAX_SOCKET_PATH}. Install under a shorter prefix: DEVBOX_PREFIX=/path scripts/install-macos.sh.')


def install(layout, port, workspace, login_path, remote_control=True, chrome=True, public_url=''):
    _check_launch_agents(layout)
    layout.data.mkdir(parents=True, exist_ok=True)
    layout.data.chmod(0o700)
    backup = back_up(layout)
    write_shims(layout, login_path)
    skipped = link_clis(layout)
    notes = bootstrap.install_hooks(layout.app, layout.home, remote_control=remote_control, chrome=chrome,
                                    python=str(layout.python), kind='native')
    install_flags = [flag for flag, on in (('--no-remote-control', remote_control), ('--no-chrome', chrome)) if not on]
    write_launch_agent(layout, port, workspace, login_path, public_url, install_flags)
    if backup:
        print(f'Backed up your agent settings to {backup}')
    for link in skipped:
        print(f'Skipped: {link} exists and is not devbox\'s; run {layout.bin / Path(link).name} instead')
    for note in notes:
        print('Skipped: ' + note)


def uninstall(layout):
    """Remove devbox's hooks, MCP server, plugin and skill links, and the CLI links. The
    remote control and Claude in Chrome preferences stay, as `bootstrap.py --remove` keeps them."""
    unlink_clis(layout)
    for path in bootstrap.remove(layout.home, layout.app):
        print(f'Removed devbox entries from {path}')
    for other in bootstrap.remaining(layout.home):
        print(f'Kept devbox hooks and MCP server for the install at {other}')
    layout.plist.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('install', 'uninstall'))
    parser.add_argument('--prefix', required=True)
    parser.add_argument('--port', type=int, default=7680)
    parser.add_argument('--workspace', default=str(Path.home()))
    parser.add_argument('--login-path', default=os.environ.get('PATH', ''))
    parser.add_argument('--no-remote-control', action='store_true')
    parser.add_argument('--no-chrome', action='store_true')
    parser.add_argument('--public-url', default='', help='https://NAME when Caddy serves a friendly hostname')
    args = parser.parse_args(argv)
    layout = Layout(args.prefix)
    if args.action == 'install':
        check_socket_path(layout)
        install(layout, args.port, args.workspace, args.login_path,
                remote_control=not args.no_remote_control, chrome=not args.no_chrome, public_url=args.public_url)
    else:
        uninstall(layout)


if __name__ == '__main__':
    sys.exit(main())
