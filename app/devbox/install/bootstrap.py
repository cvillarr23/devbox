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
import time
from pathlib import Path

from devbox.install import release
from devbox.paths import APP_ROOT
from devbox.store import settings_registry


ROOT = APP_ROOT
SKILLS = ('devbox-notes', 'devbox-browser', 'devbox-spawn', 'devbox-msg', 'devbox-needs', 'devbox-journal', 'devbox-todo',
          'devbox-bao-elevate', 'devbox-handoff', 'devbox-work-manager')
MARKETPLACE = 'devbox'
PLUGIN_ID = 'devbox@devbox'
INSTALLS = '.config/devbox/installs.json'
AGENT_ENTRY = '.config/devbox/agent-entry'
# Codex hands a stdio MCP server only a few variables (HOME, PATH, ...) unless told to forward more.
CODEX_MCP_ENV = ('DEVBOX_APP_DIR', 'DEVBOX_PYTHON', 'DEVBOX_BIN_DIR', 'DEVBOX_STATE_DIR', 'DEVBOX_SOCKET',
                 'DEVBOX_NATIVE', 'DEVBOX_SESSION', 'ZELLIJ_SESSION_NAME', 'ZELLIJ_PANE_ID')
BUNDLE_MARKERS = ('/.local/share/devbox/', '/Library/Application Support/devbox/', '/opt/devbox/')
EVENTS = ['SessionStart', 'UserPromptSubmit', 'PreToolUse', 'PostToolUse',
          'PermissionRequest', 'Stop', 'SessionEnd', 'Interrupt']
# Codex 0.180 added the subagent and compaction hooks that feed the progress signals (hook_signals).
# Older Codex ignores events it doesn't know, so user installs register these whatever Codex they run.
CODEX_EVENTS = EVENTS + ['SubagentStart', 'SubagentStop', 'PreCompact']
# Claude has Notification rather than Interrupt, and the failures that end a tool call or a turn
# without PostToolUse or Stop, which Codex has no event for, and the calls auto mode refuses.
CLAUDE_EVENTS = EVENTS[:-1] + ['Notification', 'PostToolUseFailure', 'PermissionDenied', 'StopFailure',
                               'SubagentStart', 'SubagentStop', 'PreCompact']


def remote_control_enabled(env=None):
    return settings_registry.get('agents.claude_remote_control', env)


def claude_in_chrome_enabled(env=None):
    return settings_registry.get('agents.claude_in_chrome', env)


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


def _write_atomic(path, text, mode=None):
    """Replace path in one step so a reader never sees a half-written file.

    It keeps the file's mode, or uses 0600 for a new one, unless `mode` is given: managed settings are
    written by root for agents that run as another user, so they must stay world-readable.
    """
    if mode is None:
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


def installs(home):
    """The devbox installs registered on this account, by app root, whose code is still there.

    A native install and an SSH helper can share one account; each registers here so that
    removing one leaves the other's hooks and MCP server in place.
    """
    try:
        found = json.loads((Path(home) / INSTALLS).read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(found, dict):
        return {}
    return {root: info for root, info in found.items()
            if isinstance(info, dict) and (Path(root) / 'devbox-status').is_file()}


def _save_installs(home, found):
    path = Path(home) / INSTALLS
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_atomic(path, json.dumps(found, indent=2, sort_keys=True) + '\n')


def _same_root(a, b):
    return str(a) == str(b) or Path(a).resolve() == Path(b).resolve()


def register(home, root, python, kind):
    """Record this install and return every registered one."""
    found = {r: info for r, info in installs(home).items() if not _same_root(r, root)}
    found[str(root)] = {'python': python, 'plugin_base': str(plugin_base(root)), 'kind': kind, 'at': time.time()}
    _save_installs(home, found)
    return found


def _unregister(home, root):
    """Drop this install from the registry and return the ones left."""
    found = {r: info for r, info in installs(home).items() if not _same_root(r, root)}
    if found:
        _save_installs(home, found)
    else:
        (Path(home) / INSTALLS).unlink(missing_ok=True)
    return found


def default_install(found):
    """(root, info) of the install a session no gateway started uses: the native one, else the newest."""
    return max(found.items(), key=lambda item: (item[1].get('kind') == 'native', item[1].get('at', 0)))


def agent_entry(home):
    return Path(home) / AGENT_ENTRY


def write_agent_entry(home, found):
    """The one command devbox's user hooks and MCP server run, whichever install wrote them.

    A gateway puts DEVBOX_APP_DIR and DEVBOX_PYTHON in the sessions it starts, so a session
    runs the code of the gateway that started it. Anything else (a Terminal claude, a session
    from before this entry existed) runs the default install's, which does nothing outside devbox.
    """
    root, info = default_install(found)
    text = ('#!/bin/sh\n'
            '# Written by devbox bootstrap from installs.json; runs TOOL from the devbox install that started this session.\n'
            'tool=$1; shift\n'
            'if [ -n "${DEVBOX_APP_DIR:-}" ] && [ -f "$DEVBOX_APP_DIR/$tool" ]; then\n'
            '  exec "${DEVBOX_PYTHON:-python3}" "$DEVBOX_APP_DIR/$tool" "$@"\n'
            'fi\n'
            f'exec {shlex.quote(info["python"])} {shlex.quote(root)}/"$tool" "$@"\n')
    path = agent_entry(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.is_file() or path.read_text() != text:
        _write_atomic(path, text)
    path.chmod(0o755)


def _legacy_server(script):
    """An MCP server path an older bootstrap registered directly, before the shared entry."""
    return isinstance(script, str) and script.endswith('/mcp_server.py') and any(m in script for m in BUNDLE_MARKERS)


def _ours(entry, script, home):
    """A `devbox` MCP entry bootstrap wrote: the shared entry, this bundle's server, or an older install's."""
    if not isinstance(entry, dict):
        return False
    args = entry.get('args') or []
    return args[:1] == [str(agent_entry(home))] or args == [script] or (len(args) == 1 and _legacy_server(args[0]))


def _codex_table(text):
    """(start, end) of the [mcp_servers.devbox] tables in config.toml, or None."""
    match = CODEX_MCP_TABLE.search(text)
    if not match:
        return None
    end = re.compile(r'^\s*\[(?!mcp_servers\.("devbox"|devbox)[.\]])', re.M).search(text, match.end())
    return match.start(), end.start() if end else len(text)


def _codex_ours(table, home):
    return str(agent_entry(home)) in table or any(_legacy_server(s) for s in re.findall(r'"([^"]*mcp_server\.py)"', table))


def install_mcp(root, home, chrome=None, python='python3'):
    """Register the devbox MCP server for Claude and Codex in the user's own config.

    Same rule as the hooks: other entries are never touched, and an existing
    `devbox` entry is the user's to keep, unless bootstrap wrote it (for any install).
    Symlinked configs are skipped.
    Managed config is not used because Claude treats managed-mcp.json as the
    only MCP source.

    The entry runs the shared agent entry, which starts the server of the install
    that started the session; `root` and `python` only identify this bundle's
    older entries.

    With `chrome` (default: DEVBOX_CLAUDE_IN_CHROME), Claude in Chrome is turned on
    for Claude unless the user already chose with /chrome. Claude only auto-enables
    it when the extension is in a local Chrome profile, and devbox's Chrome is
    reached through Anthropic's bridge from every target instead.
    """
    chrome = claude_in_chrome_enabled() if chrome is None else chrome
    home = Path(home)
    home.mkdir(parents=True, exist_ok=True)
    script = str(Path(root) / 'mcp_server.py')
    entry_path = str(agent_entry(home))
    entry = {'type': 'stdio', 'command': '/bin/sh', 'args': [entry_path, 'mcp_server.py'], 'env': {}}
    claude = home / '.claude.json'
    if not _symlinked(claude, f'"mcpServers": {{"devbox": {json.dumps(entry)}}}'):
        try:
            content = json.loads(claude.read_text()) if claude.exists() else {}
            servers = content.setdefault('mcpServers', {})
            changed = 'devbox' not in servers or (_ours(servers['devbox'], script, home) and servers['devbox'] != entry)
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
    table = (f'[mcp_servers.devbox]\ncommand = "/bin/sh"\nargs = [{json.dumps(entry_path)}, "mcp_server.py"]\n'
             f'env_vars = [{", ".join(json.dumps(v) for v in CODEX_MCP_ENV)}]\n')
    if not _symlinked(codex, table):
        text = codex.read_text() if codex.exists() else ''
        _install_codex_table(codex, text, table, home)


def _install_codex_table(codex, text, table, home):
    """Append the devbox table, or replace one bootstrap wrote; a table of the user's stays."""
    span = _codex_table(text)
    if span and (text[span[0]:span[1]].strip() == table.strip() or not _codex_ours(text[span[0]:span[1]], home)):
        return
    if span:
        rest = text[span[1]:]
        text = text[:span[0]] + table + ('\n' + rest.lstrip('\n') if rest.strip() else '')
    else:
        text += ('\n' if text and not text.endswith('\n\n') else '') + table
    codex.parent.mkdir(parents=True, exist_ok=True)
    _backup_once(codex)
    _write_atomic(codex, text)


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


def install_hooks(root, home, managed=False, remote_control=None, chrome=None, python='python3', kind='helper'):
    """Install hooks; return notes for user settings left alone because they are symlinked.

    `python` runs the hooks and the MCP server. On a target it is the absolute interpreter
    bootstrap found on the environment's path: agents the user starts outside devbox (a
    Terminal on a Mac) get a PATH whose python3 may be too old for the helper.

    User hooks run the shared agent entry, so a native install and an SSH helper (`kind`)
    on one account write the same hooks and each session reports to its own gateway.
    """
    home = Path(home)
    notes = []
    if not managed:
        write_agent_entry(home, register(home, root, python, kind))
    for agent in ('claude', 'codex'):
        command = _hook_command(root, home, managed, python, agent)
        if managed:
            if agent == 'codex':
                path = Path('/etc/codex/requirements.toml')
                text = '[features]\nhooks = true\n\n[hooks]\nmanaged_dir = ' + json.dumps(str(root)) + '\n'
                for event in CODEX_EVENTS:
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
            env = content.setdefault('env', {})
            env['DISABLE_AUTOUPDATER'] = '1'
            if agent == 'claude':
                # Claude 2.1.358 prefills the idle input box with a suggestion that the idle-box check can't tell from typed text.
                env['CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION'] = 'false'
        if managed and agent == 'claude':
            # Marketplace only: enabling lives in user settings (home_setup) so users can disable it.
            content.setdefault('extraKnownMarketplaces', {}).update(managed_plugin['extraKnownMarketplaces'])
        hooks = content.setdefault('hooks', {})
        events = CODEX_EVENTS if agent == 'codex' else CLAUDE_EVENTS
        for event in events:
            groups = [g for g in hooks.get(event, []) if not _devbox_group(g)]
            group = {'hooks': [{'type': 'command', 'command': command, 'timeout': 3 if event in ('SessionEnd', 'Interrupt') else 5}]}
            if event == 'Notification':
                group['matcher'] = 'permission_prompt|elicitation_dialog'
            hooks[event] = groups + [group]
        if json.dumps(content, sort_keys=True) != before:
            path.parent.mkdir(parents=True, exist_ok=True)
            _backup_once(path)
            _write_atomic(path, json.dumps(content, indent=2) + '\n', mode=0o644 if managed else None)
        if agent == 'claude' and not managed:
            if remote_control is not None:
                ensure_remote_control(path, remote_control)
            if not enable_plugin(path, plugin_base(root)):
                print(_plugin_note(path), file=sys.stderr)
    install_skills(root, home)
    if not managed:
        install_mcp(root, home, chrome, python)
    return notes


def _hook_command(root, home, managed, python, agent):
    """The image's managed hooks run its own code; user hooks run the shared agent entry."""
    if managed:
        return shlex.join([python, str(Path(root) / 'devbox-status'), 'hook', '--agent', agent])
    return shlex.join(['/bin/sh', str(agent_entry(home)), 'devbox-status', 'hook', '--agent', agent])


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
    """Remove the [mcp_servers.devbox] table bootstrap appended and its subtables, up to the next table."""
    if not path.is_file() or path.is_symlink():
        return False
    text = path.read_text()
    span = _codex_table(text)
    if not span:
        return False
    head, rest = text[:span[0]], text[span[1]:]
    _write_atomic(path, head.rstrip('\n') + ('\n' if head.strip() else '') + rest)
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
    PREFIX/current/app, which is what its skill links point through. While another install
    is still registered, only this one's skill links go and the shared entries are handed
    over to the other; see remaining().

    remoteControlAtStartup and the Claude in Chrome keys stay: once written they read the
    same as a choice the user made. Returns the files changed.
    """
    home = Path(home)
    left = _unregister(home, root)
    if left:
        _hand_over(home, root, left)
        return []
    agent_entry(home).unlink(missing_ok=True)
    changed = [path for path, edits in (
        (home / '.claude/settings.json', (_strip_hooks, _strip_plugin)),
        (home / '.codex/hooks.json', (_strip_hooks,)),
        (home / '.claude.json', (_strip_mcp,)),
    ) if _edit_json(path, *edits)]
    if _strip_codex_mcp(home / '.codex/config.toml'):
        changed.append(home / '.codex/config.toml')
    _remove_skill_links(home, root)
    return changed


def _hand_over(home, root, left):
    """Point the shared entry, the plugin marketplace and skill links at an install that stays."""
    write_agent_entry(home, left)
    survivor, info = default_install(left)
    _remove_skill_links(home, root)
    settings = home / '.claude/settings.json'
    if settings.is_file():
        enable_plugin(settings, Path(info['plugin_base']))
    install_skills(Path(survivor), home)


def remaining(home):
    """App roots of the installs still registered, for an uninstall to name."""
    return sorted(installs(home))


BUNDLE_APP_FILES = ('remote.py', 'devbox/remote/remote.py', 'devbox/install/diagnostics.py', 'devbox/install/report.py', 'bootstrap.py', 'devbox/install/bootstrap.py', 'devbox/store/devbox_store.py', 'devbox/agents/agent_process.py', 'devbox/agents/proc_info.py', 'devbox/agents/listen_ports.py', 'devbox/agents/codex_daemon.py', 'devbox/agents/agent_state.py', 'devbox/agents/harnesses.py', 'devbox/agents/lifecycle.py', 'devbox/agents/pi_install.py', 'devbox/agents/pi_extension.js', 'devbox/agents/pi_models.py', 'devbox-status', 'devbox/cli/devbox_status.py', 'cli.py', 'devbox/cli/cli.py', 'devbox/agents/current_session.py', 'devbox/runtime/spawn.py', 'devbox/runtime/attach.py', 'devbox/runtime/model_sources.py', 'devbox/runtime/spend_sources.py', 'devbox/runtime/clipboard.py', 'devbox/runtime/uploads.py', 'devbox/messaging/messages.py', 'devbox/store/events.py', 'devbox/store/counter_spool.py', 'devbox/agents/pane_input.py', 'devbox/agents/prompt_templates.py', 'devbox/agents/prompt_answer.py', 'devbox/store/work_items.py', 'devbox/store/pane_layouts.py', 'mcp_server.py', 'devbox/cli/mcp_server.py', 'devbox/store/user_config.py', 'devbox/store/settings_registry.py', 'devbox/store/themes.py', 'devbox/install/release.py', 'devbox/usage.py', 'devbox/hook_signals.py', 'devbox/redact.py', 'devbox/__init__.py', 'devbox/secrets/__init__.py', 'devbox/store/__init__.py', 'devbox/agents/__init__.py', 'devbox/messaging/__init__.py', 'devbox/widgets/__init__.py', 'devbox/install/__init__.py', 'devbox/remote/__init__.py', 'devbox/runtime/__init__.py', 'devbox/cli/__init__.py', 'devbox/paths.py', 'devbox/version.py', 'devbox/secrets/vault_token.py', 'devbox/secrets/gh_token.py', 'devbox/secrets/secrets_config.py', 'devbox/secrets/key_ref.py', 'devbox/secrets/service_login.py', 'devbox/secrets/keychain.py', 'devbox/secrets/bao_elevate.py', 'devbox/secrets/ssh_elevated.py', 'devbox/store/providers.py', 'devbox/widgets/widgets.py', 'devbox/widgets/needs.py', 'devbox/widgets/todo.py', 'devbox/widgets/journal.py', 'devbox/messaging/hook_context.py', 'devbox/messaging/adapters.py', 'devbox/widgets/journal_import.py', 'devbox/widgets/board.py', 'devbox/agents/git_status.py', 'devbox/agents/session_details.py')


def bundle_sources():
    """(archive name, path) of every file in the helper bundle, sorted by name."""
    sources = {name: ROOT / name for name in BUNDLE_APP_FILES}
    sources['zellij.kdl'] = ROOT.parent / 'config/zellij.kdl'
    sources['layout.kdl'] = ROOT.parent / 'config/layout.kdl'
    sources['bin/pi'] = ROOT.parent / 'bin/pi'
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
    from devbox.store.environments import run, transport, with_path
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
    for other in remaining(Path.home()):
        print(f'Kept devbox hooks and MCP server for the install at {other}.')
    print('Kept remoteControlAtStartup and claudeInChromeDefaultEnabled; edit them in Claude Code if you want them off.')
