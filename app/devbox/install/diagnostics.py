"""Tool versions, platform, confinement and hook permissions; never inspect login state or prompts."""
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys

from devbox.agents import agent_process, pi_install, pi_models
from devbox.paths import APP_ROOT
from devbox.secrets import secrets_config

ROOT = APP_ROOT
MANAGED_SETTINGS = {'codex': Path('/etc/codex/requirements.toml'),
                    'claude': Path('/Library/Application Support/ClaudeCode/managed-settings.json'
                                   if sys.platform == 'darwin' else '/etc/claude-code/managed-settings.json')}


def _read(path):
    try:
        return Path(path).read_text()
    except OSError:
        return None


def confinement():
    """AppArmor label and seccomp mode of this process, as the kernel reports them.

    The label is `unconfined` on a Linux host running the container without a profile,
    and None on Docker Desktop, whose kernel has no AppArmor and so no label file;
    seccomp mode 2 means the custom filter is loaded. macOS has neither: there Codex
    confines its commands with Seatbelt.
    """
    if sys.platform == 'darwin':
        return {'apparmor': None, 'seccomp': None, 'sandbox': 'seatbelt'}
    apparmor = _read('/proc/self/attr/current')
    status = _read('/proc/self/status') or ''
    seccomp = next((line.split(':', 1)[1].strip() for line in status.splitlines()
                    if line.startswith('Seccomp:')), None)
    return {'apparmor': apparmor.strip('\x00\n ') if apparmor is not None else None,
            'seccomp': int(seccomp) if seccomp and seccomp.isdigit() else None}


IMAGE_HINTS = {'gh': 'Rebuild the image; the GitHub CLI is installed from the pinned GH_VERSION release.',
               'bao': 'Rebuild the image; the OpenBao CLI is installed from the pinned BAO_VERSION release.',
               'vault': 'The image does not bundle the HashiCorp Vault CLI (BUSL-1.1); install it or mount a vault '
                        'binary on PATH. devbox itself only needs the HTTP API.',
               'go': 'Rebuild the image; the Go toolchain is installed from the pinned GO_VERSION release.'}
BREW_HINTS = {'gh': 'brew install gh', 'bao': 'brew install openbao', 'vault': 'brew install hashicorp/tap/vault',
              'go': 'brew install go',
              'zellij': 'brew install zellij', 'ttyd': 'brew install ttyd'}
MAC_CHROME = Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')


def _executable(name):
    """Path of a tool on PATH; on macOS Chrome is an app bundle, not a command."""
    found = shutil.which(name)
    if not found and name == 'google-chrome' and sys.platform == 'darwin' and MAC_CHROME.is_file():
        return str(MAC_CHROME)
    return found


def _hooks_present(path):
    text = _read(path)
    return bool(text) and 'devbox-status' in text


def _agent_settings(agent, home):
    """Whether devbox hooks (and, for claude, remote control and Claude in Chrome) are active for one agent.

    A symlinked user file is reported, not followed for writes: bootstrap leaves it to
    the dotfiles that manage it.
    """
    from devbox.install.bootstrap import managed_link
    user = home / f'.{agent}' / ('hooks.json' if agent == 'codex' else 'settings.json')
    managed = MANAGED_SETTINGS[agent]
    target = managed_link(user)
    hooks = _hooks_present(user) or _hooks_present(managed)
    entry = {'path': str(user), 'state': 'managed-link' if target else 'ok' if user.exists() else 'missing',
             'hooks': hooks}
    if target:
        entry['link_target'] = str(target)
    if not hooks:
        entry['hint'] = (f'hooks not installed: {user.name} is managed by {target}; add the devbox hooks there'
                         if target else 'hooks not installed: run devbox env bootstrap')
    if agent == 'claude':
        try:
            value = json.loads(_read(user) or '{}').get('remoteControlAtStartup')
        except ValueError:
            value = None
        entry['remote_control'] = value if isinstance(value, bool) else None
        try:
            value = json.loads(_read(home / '.claude.json') or '{}').get('claudeInChromeDefaultEnabled')
        except ValueError:
            value = None
        entry['claude_in_chrome'] = value if isinstance(value, bool) else None
    return entry


def agent_settings(home=None):
    home = Path(home) if home else Path.home()
    return {agent: _agent_settings(agent, home) for agent in ('claude', 'codex')}


AGENT_PACKAGES = {'codex': '@openai/codex', 'claude': '@anthropic-ai/claude-code'}


def latest_version(package):
    """Latest published npm version, or None when offline or npm is missing."""
    npm = shutil.which('npm')
    if not npm:
        return None
    try:
        result = subprocess.run([npm, 'view', package, 'version'], capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return (result.stdout.strip() or None) if result.returncode == 0 else None


def codex_login(timeout=5):
    """What `codex login status` says, read-only (it never starts a login): {'checked', 'logged_in', 'detail'}.
    checked is False when codex is missing or the check failed, so nothing is claimed either way. A provider
    configured with its own API key can work while this reports no login, so callers warn, never refuse."""
    executable = _executable('codex')
    if not executable:
        return {'checked': False, 'logged_in': False, 'detail': 'codex not found'}
    try:
        result = subprocess.run([executable, 'login', 'status'], capture_output=True, text=True, timeout=timeout,
                                stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return {'checked': False, 'logged_in': False, 'detail': 'codex login status failed or timed out'}
    output = (result.stdout.strip() or result.stderr.strip()).splitlines()
    return {'checked': True, 'logged_in': result.returncode == 0, 'detail': output[0][:200] if output else ''}


def report():
    tools = {}
    for name, args in (
        ('codex', ['--version']), ('claude', ['--version']), ('pi', ['--version']), ('zellij', ['--version']),
        ('ttyd', ['--version']), ('google-chrome', ['--version']), ('node', ['--version']),
        ('python3', ['--version']), ('git', ['--version']),
        ('kubectl', ['version', '--client', '-o', 'json']), ('gh', ['--version']), (secrets_config.cli(), ['version']),
        ('go', ['version']),
    ):
        executable = _executable(name)
        entry = {'available': bool(executable)}
        if executable:
            try:
                result = subprocess.run([executable, *args], capture_output=True, text=True, timeout=3)
                output = result.stdout.strip() or result.stderr.strip()
                if name == 'kubectl' and result.returncode == 0:
                    output = json.loads(output)['clientVersion']['gitVersion']
                entry.update(version=output.splitlines()[0][:300] if output else '', ok=result.returncode == 0)
            except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
                entry['ok'] = False
        if name in AGENT_PACKAGES and entry.get('version'):
            # Pinned by the image (CLAUDE_VERSION/CODEX_VERSION); self-update is disabled.
            latest = latest_version(AGENT_PACKAGES[name])
            if latest:
                entry['latest'] = latest
                entry['stale'] = latest not in entry['version'].split()
        hints = BREW_HINTS if sys.platform == 'darwin' else IMAGE_HINTS
        if not executable and name in hints:
            entry['hint'] = hints[name]
        tools[name] = entry
    sandbox = {'supported': False}
    if shutil.which('codex'):
        try:
            result = subprocess.run(['codex', 'sandbox', '--', 'true'], capture_output=True, text=True, timeout=5)
            sandbox['supported'] = result.returncode == 0
            if result.returncode:
                sandbox['error'] = result.stderr.strip().splitlines()[0][:300] if result.stderr.strip() else 'Sandbox probe failed'
        except (OSError, subprocess.TimeoutExpired):
            sandbox['error'] = 'Sandbox probe failed or timed out'
    pi_state = pi_install.check()
    pi_state['providers'] = pi_models.providers_report()
    pi_state['process_detection'] = bool(pi_state['executable'] and agent_process.agent_for_argv([pi_state['executable']]) == 'pi')
    return {'platform': {'machine': platform.machine(), 'system': platform.system()}, 'confinement': confinement(),
            'sandbox': sandbox, 'tools': tools, 'agent_settings': agent_settings(), 'pi': pi_state,
            'logins': {'codex': codex_login()} if tools['codex']['available'] else {}, 'hook_permissions': {
        'helper_readable': os.access(ROOT / 'devbox-status', os.R_OK),
        'codex_managed_readable': os.access(MANAGED_SETTINGS['codex'], os.R_OK),
        'codex_user_readable': os.access(Path.home() / '.codex/hooks.json', os.R_OK),
        'claude_managed_readable': os.access(MANAGED_SETTINGS['claude'], os.R_OK),
        'claude_user_readable': os.access(Path.home() / '.claude/settings.json', os.R_OK),
    }}
