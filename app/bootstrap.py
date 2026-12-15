"""Explicit helper installation; user hooks retain the agent's trust review."""
import base64
import functools
import hashlib
import io
import json
import os
import re
import shlex
import sys
import tarfile
from pathlib import Path

import release


ROOT = Path(__file__).resolve().parent
SKILLS = ('devbox-notes', 'devbox-browser', 'devbox-spawn', 'devbox-msg')
MARKETPLACE = 'devbox'
PLUGIN_ID = 'devbox@devbox'
EVENTS = ['SessionStart', 'UserPromptSubmit', 'PreToolUse', 'PostToolUse',
          'PermissionRequest', 'Stop', 'SessionEnd', 'Interrupt']


def remote_control_enabled(env=None):
    value = (os.environ if env is None else env).get('DEVBOX_CLAUDE_REMOTE_CONTROL', '1')
    return value.strip().lower() not in ('0', 'false', 'no', 'off')


def claude_in_chrome_enabled(env=None):
    value = (os.environ if env is None else env).get('DEVBOX_CLAUDE_IN_CHROME', '1')
    return value.strip().lower() not in ('0', 'false', 'no', 'off')


def _backup_once(path):
    backup = path.with_suffix(path.suffix + '.pre-devbox')
    if path.exists() and not backup.exists():
        backup.write_bytes(path.read_bytes())


def managed_link(path):
    """Return where a symlinked settings file (or its directory) points, else None.

    Dotfiles installers link agent settings into their checkout; writing through the
    link would put devbox's entries in the user's repo.
    """
    path = Path(path)
    for candidate in (path, path.parent):
        if candidate.is_symlink():
            return candidate.resolve()
    return None


def ensure_remote_control(path, enabled):
    """Set remoteControlAtStartup in user settings unless the user already chose a value.

    Managed settings cannot carry it: they are root-owned and fixed at image build,
    and they would override the user's own choice.
    """
    path = Path(path)
    if managed_link(path):
        return
    content = json.loads(path.read_text()) if path.exists() else {}
    if 'remoteControlAtStartup' in content:
        return
    content['remoteControlAtStartup'] = bool(enabled)
    path.parent.mkdir(parents=True, exist_ok=True)
    _backup_once(path)
    _write_atomic(path, json.dumps(content, indent=2) + '\n')


def _managed_note(agent, path, target):
    return f'{agent}: hooks not installed: {path.name} is managed by {target}; add the devbox hooks there'


CODEX_MCP_TABLE = re.compile(r'^\s*\[mcp_servers\.("devbox"|devbox)(\.[^\]]*)?\]', re.M)


def _write_atomic(path, text):
    """Replace path in one step so a reader never sees a half-written file, keeping its mode."""
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
    tmp = path.with_name(f'.{path.name}.devbox-tmp')
    try:
        tmp.write_text(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _symlinked(path, hint):
    """A symlinked config is managed elsewhere (dotfiles), so never write through it."""
    if not path.is_symlink():
        return False
    print(f'devbox: not registering MCP server, {path} is a symlink; add this there:\n{hint}', file=sys.stderr)
    return True


def _ours(entry, script):
    """A `devbox` MCP entry bootstrap wrote: it runs this bundle's server, so its interpreter may be refreshed."""
    return isinstance(entry, dict) and entry.get('args') == [script]


def install_mcp(root, home, chrome=None, python='python3'):
    """Register the devbox MCP server for Claude and Codex in the user's own config.

    Same rule as the hooks: other entries are never touched, and an existing
    `devbox` entry is the user's to keep, unless it is the one bootstrap wrote
    for this bundle. Symlinked configs are skipped.
    Managed config is not used because Claude treats managed-mcp.json as the
    only MCP source.

    With `chrome` (default: DEVBOX_CLAUDE_IN_CHROME), Claude in Chrome is turned on
    for Claude unless the user already chose with /chrome. Claude only auto-enables
    it when the extension is in a local Chrome profile, and devbox's Chrome is
    reached through Anthropic's bridge from every target instead.
    """
    chrome = claude_in_chrome_enabled() if chrome is None else chrome
    home = Path(home)
    home.mkdir(parents=True, exist_ok=True)
    script = str(Path(root) / 'mcp_server.py')
    entry = {'type': 'stdio', 'command': python, 'args': [script], 'env': {}}
    claude = home / '.claude.json'
    if not _symlinked(claude, f'"mcpServers": {{"devbox": {json.dumps(entry)}}}'):
        try:
            content = json.loads(claude.read_text()) if claude.exists() else {}
            servers = content.setdefault('mcpServers', {})
            changed = 'devbox' not in servers or (_ours(servers['devbox'], script) and servers['devbox'] != entry)
            if changed:
                servers['devbox'] = entry
            if chrome and 'claudeInChromeDefaultEnabled' not in content:
                # The first-run notice would block a spawned session's prompt.
                content.setdefault('hasCompletedClaudeInChromeOnboarding', True)
                content['claudeInChromeDefaultEnabled'] = changed = True
            if changed:
                _backup_once(claude)
                _write_atomic(claude, json.dumps(content, indent=2) + '\n')
        except (ValueError, AttributeError):
            print(f'devbox: not registering MCP server, cannot parse {claude}', file=sys.stderr)
    codex = home / '.codex/config.toml'
    table = f'[mcp_servers.devbox]\ncommand = {json.dumps(python)}\nargs = [{json.dumps(script)}]\n'
    if not _symlinked(codex, table):
        text = codex.read_text() if codex.exists() else ''
        if not CODEX_MCP_TABLE.search(text):
            codex.parent.mkdir(parents=True, exist_ok=True)
            _backup_once(codex)
            _write_atomic(codex, text + ('\n' if text and not text.endswith('\n\n') else '') + table)


def plugin_base(root):
    """Directory holding .claude-plugin/ and plugins/: the bundle root remotely, /opt/devbox in the image."""
    root = Path(root)
    return root if (root / '.claude-plugin').is_dir() else root.parent


def plugin_settings(base):
    return {
        'extraKnownMarketplaces': {MARKETPLACE: {'source': {'source': 'directory', 'path': str(base)}}},
        'enabledPlugins': {PLUGIN_ID: True},
    }


def enable_plugin(path, base):
    """Register the devbox marketplace and enable its plugin in user settings.

    Values the user already set (including enabledPlugins false) are kept. A symlinked
    settings file is not ours to write through, so it is skipped; returns False then.
    """
    path = Path(path)
    if managed_link(path):
        return False
    content = json.loads(path.read_text()) if path.exists() else {}
    wanted = plugin_settings(base)
    before = json.dumps(content, sort_keys=True)
    # The marketplace path is devbox-owned and moves with the bundle, so always refresh it.
    content.setdefault('extraKnownMarketplaces', {})[MARKETPLACE] = wanted['extraKnownMarketplaces'][MARKETPLACE]
    content.setdefault('enabledPlugins', {}).setdefault(PLUGIN_ID, True)
    if json.dumps(content, sort_keys=True) != before:
        path.parent.mkdir(parents=True, exist_ok=True)
        _backup_once(path)
        _write_atomic(path, json.dumps(content, indent=2) + '\n')
    return True


def _owned_link(target, base):
    """True for a symlink into a devbox bundle: this one, the image's, or a remote one."""
    if not target.is_symlink():
        return False
    dest = os.readlink(target)
    in_bundle = dest.startswith((str(base) + '/', '/opt/devbox/')) or '/.local/share/devbox/' in dest
    return in_bundle and Path(dest).name in SKILLS


def plugin_installed(home):
    try:
        data = json.loads((Path(home) / '.claude/plugins/installed_plugins.json').read_text())
        return bool(data.get('plugins', {}).get(PLUGIN_ID))
    except (OSError, ValueError, AttributeError):
        return False


def install_skills(root, home):
    """Link skills for Codex and migrate the old Claude links to the plugin.

    Owned Claude links are re-pointed at the bundle until Claude Code has actually
    installed the plugin, then removed, so no session is left without skills.
    Only symlinks into a devbox bundle are replaced or removed; user skills are kept.
    """
    home = Path(home)
    base = plugin_base(root)
    skills = base / 'plugins/devbox/skills'
    for skill in SKILLS:
        legacy = home / '.claude/skills' / skill
        if _owned_link(legacy, base):
            legacy.unlink()
            if not plugin_installed(home):
                legacy.symlink_to(skills / skill)
        target = home / '.codex/skills' / skill
        if _owned_link(target, base):
            target.unlink()
        if not target.exists() and not target.is_symlink():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.symlink_to(skills / skill)


def _plugin_note(path):
    return f'devbox plugin not enabled: {path} is a symlink; add enabledPlugins "{PLUGIN_ID}" and the devbox marketplace there'


def install_hooks(root, home, managed=False, remote_control=None, chrome=None, python='python3'):
    """Install hooks; return notes for user settings left alone because they are symlinked.

    `python` runs the hooks and the MCP server. On a target it is the absolute interpreter
    bootstrap found on the environment's path: agents the user starts outside devbox (a
    Terminal on a Mac) get a PATH whose python3 may be too old for the helper.
    """
    home = Path(home)
    notes = []
    for agent in ('claude', 'codex'):
        command = shlex.join([python, str(root / 'devbox-status'), 'hook', '--agent', agent])
        if managed:
            if agent == 'codex':
                path = Path('/etc/codex/requirements.toml')
                text = '[features]\nhooks = true\n\n[hooks]\nmanaged_dir = ' + json.dumps(str(root)) + '\n'
                for event in EVENTS:
                    text += f'\n[[hooks.{event}]]\n[[hooks.{event}.hooks]]\ntype = "command"\ncommand = {json.dumps(command)}\ntimeout = {3 if event in ("SessionEnd", "Interrupt") else 5}\n'
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
                # Agent versions are pinned in the image; self-update cannot write /usr/local.
                (path.parent / 'config.toml').write_text('check_for_update_on_startup = false\n')
                continue
            path = Path('/etc/claude-code/managed-settings.json')
            managed_plugin = plugin_settings(plugin_base(root))
        else:
            path = home / f'.{agent}' / ('hooks.json' if agent == 'codex' else 'settings.json')
            target = managed_link(path)
            if target:
                notes.append(_managed_note(agent, path, target))
                if agent == 'claude':
                    print(_plugin_note(path), file=sys.stderr)
                continue
        content = json.loads(path.read_text()) if path.exists() else {}
        before = json.dumps(content, sort_keys=True)
        if managed:
            content.setdefault('env', {})['DISABLE_AUTOUPDATER'] = '1'
        if managed and agent == 'claude':
            # Marketplace only: enabling lives in user settings (home_setup) so users can disable it.
            content.setdefault('extraKnownMarketplaces', {}).update(managed_plugin['extraKnownMarketplaces'])
        hooks = content.setdefault('hooks', {})
        events = EVENTS if agent == 'codex' else EVENTS[:-1] + ['Notification']
        for event in events:
            groups = [g for g in hooks.get(event, []) if not _devbox_group(g)]
            group = {'hooks': [{'type': 'command', 'command': command, 'timeout': 3 if event in ('SessionEnd', 'Interrupt') else 5}]}
            if event == 'Notification':
                group['matcher'] = 'permission_prompt|elicitation_dialog'
            hooks[event] = groups + [group]
        if json.dumps(content, sort_keys=True) != before:
            path.parent.mkdir(parents=True, exist_ok=True)
            _backup_once(path)
            _write_atomic(path, json.dumps(content, indent=2) + '\n')
        if agent == 'claude' and not managed:
            if remote_control is not None:
                ensure_remote_control(path, remote_control)
            if not enable_plugin(path, plugin_base(root)):
                print(_plugin_note(path), file=sys.stderr)
    install_skills(root, home)
    if not managed:
        install_mcp(root, home, chrome, python)
    return notes


def _devbox_group(group):
    return any('devbox-status' in h.get('command', '') for h in group.get('hooks', []))


def _strip_hooks(content):
    """Drop devbox's hook groups, and events left with none."""
    hooks = content.get('hooks', {})
    for event in list(hooks):
        hooks[event] = [g for g in hooks[event] if not _devbox_group(g)]
        if not hooks[event]:
            del hooks[event]
    if not hooks:
        content.pop('hooks', None)


def _strip_plugin(content):
    content.get('enabledPlugins', {}).pop(PLUGIN_ID, None)
    content.get('extraKnownMarketplaces', {}).pop(MARKETPLACE, None)
    for key in ('enabledPlugins', 'extraKnownMarketplaces'):
        if content.get(key) == {}:
            del content[key]


def _strip_mcp(content):
    content.get('mcpServers', {}).pop('devbox', None)


def _edit_json(path, *edits):
    """Apply edits to a JSON file in place; skip a missing, symlinked or unparseable one."""
    if not path.is_file() or managed_link(path):
        return False
    try:
        content = json.loads(path.read_text())
        before = json.dumps(content, sort_keys=True)
        for edit in edits:
            edit(content)
    except (ValueError, AttributeError):
        print(f'devbox: left {path} alone, cannot parse it', file=sys.stderr)
        return False
    if json.dumps(content, sort_keys=True) == before:
        return False
    _write_atomic(path, json.dumps(content, indent=2) + '\n')
    return True


def _strip_codex_mcp(path):
    """Remove the [mcp_servers.devbox] table bootstrap appended, up to the next table."""
    if not path.is_file() or path.is_symlink():
        return False
    text = path.read_text()
    match = CODEX_MCP_TABLE.search(text)
    if not match:
        return False
    end = re.compile(r'^\s*\[', re.M).search(text, match.end())
    rest = text[end.start():] if end else ''
    _write_atomic(path, text[:match.start()].rstrip('\n') + ('\n' if text[:match.start()].strip() else '') + rest)
    return True


def _remove_skill_links(home, root):
    for agent in ('.claude', '.codex'):
        for skill in SKILLS:
            link = home / agent / 'skills' / skill
            if _owned_link(link, plugin_base(root)):
                link.unlink()


def remove(home, root=ROOT):
    """Undo bootstrap's user-level changes: hooks, the devbox MCP server, plugin and skill links.

    `root` is the path install_hooks was given; a native install passes its unresolved
    PREFIX/current/app, which is what its skill links point through.

    remoteControlAtStartup and the Claude in Chrome keys stay: once written they read the
    same as a choice the user made. Returns the files changed.
    """
    home = Path(home)
    changed = [path for path, edits in (
        (home / '.claude/settings.json', (_strip_hooks, _strip_plugin)),
        (home / '.codex/hooks.json', (_strip_hooks,)),
        (home / '.claude.json', (_strip_mcp,)),
    ) if _edit_json(path, *edits)]
    if _strip_codex_mcp(home / '.codex/config.toml'):
        changed.append(home / '.codex/config.toml')
    _remove_skill_links(home, root)
    return changed


BUNDLE_APP_FILES = ('remote.py', 'diagnostics.py', 'bootstrap.py', 'devbox_store.py', 'agent_process.py', 'proc_info.py', 'codex_daemon.py', 'devbox-status', 'cli.py', 'current_session.py', 'spawn.py', 'messages.py', 'events.py', 'pane_input.py', 'prompt_templates.py', 'prompt_answer.py', 'work_items.py', 'mcp_server.py', 'user_config.py', 'release.py', 'usage.py', 'vault_token.py')


def bundle_sources():
    """(archive name, path) of every file in the helper bundle, sorted by name."""
    sources = {name: ROOT / name for name in BUNDLE_APP_FILES}
    sources['zellij.kdl'] = ROOT.parent / 'config/zellij.kdl'
    sources['layout.kdl'] = ROOT.parent / 'config/layout.kdl'
    for tree in ('.claude-plugin', 'plugins'):
        for path in (ROOT.parent / tree).rglob('*'):
            if path.is_file() and '__pycache__' not in path.parts:
                sources[path.relative_to(ROOT.parent).as_posix()] = path
    return sorted(sources.items())


@functools.lru_cache(maxsize=1)
def bundle_hash():
    """Content hash of the helper bundle. Builds of one release share a version, so this is
    what tells a target's helper apart from the one this gateway would install."""
    digest = hashlib.sha256()
    for name, path in bundle_sources():
        digest.update(name.encode() + b'\0' + hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def archive():
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w:gz') as tar:
        for name, path in bundle_sources():
            tar.add(path, arcname=name, recursive=False)
        stamp = tarfile.TarInfo(release.BUNDLE_STAMP)
        stamp.size = len(bundle_hash())
        tar.addfile(stamp, io.BytesIO(bundle_hash().encode()))
    return base64.b64encode(buf.getvalue()).decode()


def install_flags(config):
    """remote_install's argv flags: the environment's own choice, else the gateway's default."""
    remote_control = config.get('claude_remote_control', remote_control_enabled())
    chrome = config.get('claude_in_chrome', claude_in_chrome_enabled())
    return ['1' if remote_control else '0', '1' if chrome else '0']


async def bootstrap(config):
    from environments import run, transport, with_path
    payload = archive()
    # Fixed program; data is transferred on stdin, never interpolated in shell commands.
    program = (ROOT / 'remote_install.py').read_text()
    return (await run(transport(config, with_path(config, ['python3', '-c', program, *install_flags(config)])),
                      payload.encode(), timeout=60)).decode()


if __name__ == '__main__':
    if sys.argv[1:] != ['--remove']:
        raise SystemExit('usage: bootstrap.py --remove   (undo devbox hooks, MCP server and plugin in your home)')
    for path in remove(Path.home()):
        print(f'removed devbox entries from {path}')
    print('Kept remoteControlAtStartup and claudeInChromeDefaultEnabled; edit them in Claude Code if you want them off.')
