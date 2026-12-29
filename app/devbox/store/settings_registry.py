"""Typed registry of the gateway-wide settings the dashboard shows and edits.

Each setting resolves env > local.toml > config.toml > default, and reports which one
supplied the value. A value set by env is read-only: the UI never writes over it.
Writes go to local.toml only, never to a tracked config.toml.
"""
import json
import os
import re
import shlex
import threading
from dataclasses import dataclass
from urllib.parse import urlsplit

from devbox import usage
from devbox.store import pane_layouts, themes, user_config

# Same kinds as messages.URGENT; test_settings_registry keeps the two in step.
MESSAGE_KINDS = ('question', 'blocker', 'contract', 'review', 'github', 'update', 'done')
# Same reasons and levels as runtime/attention.py; test_attention keeps them in step.
ATTENTION_LEVELS = ('needs', 'check', 'ontrack', 'idle')
ATTENTION_REASONS = ('prompt', 'question', 'plan', 'stuck', 'ci_red', 'pr_ready', 'blocked', 'needs_item', 'step',
                     'stalled', 'unreaped', 'done', 'changes_requested', 'ci_wait', 'waiting_on', 'working', 'idle')


# What a bool may be written as in an env var; the Claude toggles have always taken 0/false/no/off.
TRUTH = {'1': True, 'true': True, 'yes': True, 'on': True, '0': False, 'false': False, 'no': False, 'off': False}


@dataclass(frozen=True)
class Setting:
    key: str            # "table.name", also the key in local.toml
    type: str           # str | int | bool | choice | kinds
    default: object     # a value, or a callable taking env for a default that depends on the install
    section: str        # any name; a new one appears in the API and page by itself
    apply: str          # live, or restart when a running gateway can't pick it up
    description: str
    env: str = None
    aliases: tuple = ()  # older env names, read after env so existing installs keep working
    choices: object = ()  # a tuple, or a callable returning one (None: unknown here, so anything passes)
    minimum: int = 0
    check: object = None  # for a str: a function returning the parsed value or raising ValueError
    hidden: bool = False  # edited by its own control, not by the Settings page
    label: str = ''     # the field's title on the Settings page, in plain words; the key shows beside it


    @property
    def table(self):
        return self.key.partition('.')[0]

    @property
    def name(self):
        return self.key.partition('.')[2]


DURATION_UNITS = {'m': 60, 'h': 3600, 'd': 86400}


def parse_duration(text):
    """Seconds in "30m", "6h" or "1d"; at least 15 minutes, so checks stay far inside GitHub's rate limit."""
    match = re.fullmatch(r'(\d+)([mhd])', text)
    seconds = int(match[1]) * DURATION_UNITS[match[2]] if match else 0
    if seconds < 900:
        raise ValueError('a duration like 30m, 6h or 1d, at least 15m')
    return seconds


def parse_window(text):
    """(start, end) minutes after midnight for "HH:MM-HH:MM", or None for empty (any time)."""
    if not text:
        return None
    match = re.fullmatch(r'([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)', text)
    if not match or match.group(1, 2) == match.group(3, 4):
        raise ValueError('a time window like 02:00-05:00, or empty')
    return int(match[1]) * 60 + int(match[2]), int(match[3]) * 60 + int(match[4])


def parse_url(text):
    """An http(s) URL with a host, or empty."""
    parts = urlsplit(text)
    if text and (parts.scheme not in ('http', 'https') or not parts.hostname):
        raise ValueError('an http(s) URL, or empty')
    return text.rstrip('/')


def parse_checkout_path(text):
    """An absolute path, one in the home directory, or empty."""
    if text and not text.startswith(('/', '~/')):
        raise ValueError('an absolute path or one starting with ~/, or empty')
    return text


def parse_installer_path(text):
    """A path inside a checkout, or empty."""
    if text.startswith(('/', '~')) or '..' in text.split('/'):
        raise ValueError('a path inside the checkout, or empty')
    return text


def parse_arguments(text):
    """Command-line arguments with shell quoting."""
    try:
        return shlex.split(text)
    except ValueError as exc:
        raise ValueError('arguments with matching quotes (%s)' % exc) from None


_AUTH_NAME = re.compile(r'[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*')


def parse_auth_name(text):
    """A Vault role or mount path, outer slashes ignored: it goes into an API path, so no "..", no empty parts."""
    text = text.strip('/')
    if not _AUTH_NAME.fullmatch(text) or '..' in text.split('/'):
        raise ValueError('letters, digits, ".", "_", "-" and "/"')
    return text


def parse_kv_path(text):
    """A folder of KV secrets, mount first."""
    path = parse_auth_name(text)
    if '/' not in path or '.' in path.split('/'):
        raise ValueError('a mount and a path below it, like secret/devbox/providers')
    return path


def _ambient_secrets_addr(env):
    """VAULT_ADDR counts for the vault provider only, so an OpenBao install never gains a login by accident."""
    return env.get('VAULT_ADDR', '').strip().rstrip('/') if get('secrets.provider', env) == 'vault' else ''


def _ambient_namespace(env):
    return (env.get('VAULT_NAMESPACE') or env.get('BAO_NAMESPACE') or '').strip()


def _native_default(native, other):
    return lambda env: native if env.get('DEVBOX_NATIVE') else other


PREVIEW_PORTS_MAX = 100


def parse_port_range(text):
    """"FIRST-LAST" (inclusive, at most PREVIEW_PORTS_MAX ports), or empty."""
    match = re.fullmatch(r'(\d{1,5})-(\d{1,5})', text)
    if text and not (match and 0 < int(match[1]) <= int(match[2]) < 65536
                     and int(match[2]) - int(match[1]) < PREVIEW_PORTS_MAX):
        raise ValueError('a port range like 7800-7809, of at most %d ports, or empty' % PREVIEW_PORTS_MAX)
    return text


LAYOUT_LEVELS = ('worker', 'pm')
LAYOUT_LIMIT = 20000


def parse_attention_levels(raw):
    """{reason: level} from "stalled=needs, done=idle": the reasons moved off their default level."""
    found = {}
    for part in (p.strip() for p in (raw or '').split(',')):
        if not part:
            continue
        reason, _, level = (x.strip() for x in part.partition('='))
        if reason not in ATTENTION_REASONS or level not in ATTENTION_LEVELS:
            raise ValueError('reason=level pairs like stalled=needs, with a reason of %s and a level of %s'
                             % (', '.join(ATTENTION_REASONS), ', '.join(ATTENTION_LEVELS)))
        found[reason] = level
    return found


def parse_layout(raw):
    """A widget layout default, {worker: {order, hidden, closed}, pm: {...}}, from a dict or its JSON text.

    Each level holds only the fields it sets; ids are short strings and closed maps ids to booleans.
    """
    try:
        value = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        raise ValueError('JSON text') from None
    if not isinstance(value, dict) or set(value) - set(LAYOUT_LEVELS):
        raise ValueError('an object with only %s' % ' and '.join(LAYOUT_LEVELS))
    if len(json.dumps(value)) > LAYOUT_LIMIT:
        raise ValueError('at most %d characters' % LAYOUT_LIMIT)
    return {level: _layout_level(fields) for level, fields in value.items()}


def _layout_level(fields):
    ids = lambda items: isinstance(items, list) and all(isinstance(i, str) and 0 < len(i) <= 64 for i in items)
    if not isinstance(fields, dict) or set(fields) - {'order', 'hidden', 'closed'}:
        raise ValueError('each level an object of order, hidden and closed')
    closed = fields.get('closed', {})
    if not ids(fields.get('order', [])) or not ids(fields.get('hidden', [])):
        raise ValueError('order and hidden as lists of widget ids')
    if not isinstance(closed, dict) or not ids(list(closed)) or not all(isinstance(v, bool) for v in closed.values()):
        raise ValueError('closed as widget ids mapped to true or false')
    return fields


def _check_pane_layouts(raw):
    try:
        return pane_layouts.parse_setting(raw)
    except ValueError as exc:
        raise ValueError('a valid set of layouts (%s)' % exc) from None


SETTINGS = (
    Setting('general.default_environment', 'str', '', 'General', 'restart',
            'Environment new top-level sessions start in. Empty means local.', env='DEVBOX_DEFAULT_ENVIRONMENT',
            label='Default environment'),
    Setting('general.workspace', 'str', '/workspace', 'General', 'live',
            'Directory a new session starts in when none is given.', env='DEVBOX_WORKSPACE',
            label='Workspace directory'),
    Setting('general.open_target', 'choice', _native_default('local', 'auto'), 'General', 'live',
            'Where links opened by a session go: auto, the gateway machine (local) or the viewer (remote). '
            'Sessions started later pick it up.', env='DEVBOX_OPEN_TARGET', choices=('auto', 'local', 'remote'),
            label='Open links on'),
    Setting('general.login_days', 'int', _native_default(365, 0), 'General', 'live',
            'Days the dashboard login cookie lasts; 0 until the browser quits. Takes effect at the next login.',
            env='DEVBOX_LOGIN_DAYS', label='Stay signed in for (days)'),
    Setting('general.preview_ports', 'str', _native_default('7800-7809', ''), 'General', 'restart',
            'Ports that serve previews of what sessions listen on, such as 7800-7809. Empty turns previews off. '
            'A container must publish them too.', env='DEVBOX_PREVIEW_PORTS', check=parse_port_range,
            label='Preview ports'),
    Setting('agents.claude_remote_control', 'bool', True, 'Agents', 'restart',
            'Turn on Claude remote control in the local home at each start, only when its key is absent. '
            'Each environment can override this in environments.yaml.', env='DEVBOX_CLAUDE_REMOTE_CONTROL',
            label='Remote control'),
    Setting('agents.claude_in_chrome', 'bool', True, 'Agents', 'restart',
            'Turn on Claude in Chrome in the local home at each start, only when its key is absent. '
            'Each environment can override this in environments.yaml.', env='DEVBOX_CLAUDE_IN_CHROME',
            label='Claude in Chrome'),
    Setting('spawn.limit', 'int', 5, 'Agents', 'live',
            'Live child sessions one session may have at once; 0 means no limit. A spawn past it is refused.',
            env='DEVBOX_SPAWN_LIMIT', label='Child session limit'),
    Setting('spawn.pr_flow', 'choice', 'ready_when_done', 'Agents', 'live',
            'When a spawned session marks its PR ready: ready_when_done (once the work is done from its side) or '
            'ready_when_green (also waits for passing checks; for repositories where Copilot review waits for ready PRs). '
            'Sessions started later pick it up.', env='DEVBOX_SPAWN_PR_FLOW',
            choices=('ready_when_done', 'ready_when_green'), label='When children mark PRs ready'),
    Setting('pm.approve_child_plans', 'bool', False, 'Agents', 'live',
            'Let a PM session approve its descendants\' plan prompts on your behalf (devbox prompts answer), '
            'so children can start in plan mode and still run unattended. Permission and question prompts '
            'stay yours. Each answer is logged with the PM that gave it.', env='DEVBOX_PM_APPROVE_CHILD_PLANS',
            label='PM approves child plans'),
    Setting('sessions.context_warn_tokens', 'int', usage.CONTEXT_WARN, 'Sessions', 'live',
            'Context size in tokens where a session shows a cost warning badge and its agent gets one notice. Every turn '
            'resends the whole context, so the cost follows the size, not the share of the window. Sessions only warn; '
            'they never hand off by themselves.', minimum=1000, label='Context warning at (tokens)'),
    Setting('sessions.context_high_tokens', 'int', usage.CONTEXT_HIGH, 'Sessions', 'live',
            'Context size in tokens where the badge turns red, the agent is told its cost and to hand off at its next milestone, and the session\'s '
            'actions menu suggests Hand off to a new session. Below the warning level it counts as that level.',
            minimum=1000, label='Context high at (tokens)'),
    Setting('sessions.context_window', 'str', 'auto', 'Sessions', 'live',
            'The context window in tokens that the badge\'s percent is measured against: auto (1M for Opus 5, Sonnet 5 and '
            'Fable 5, or when the session\'s model id ends in [1m] or its context is already past 200k, else 200k), or a '
            'number such as 1000000. It does not move the warning levels.', check=usage.parse_context_window,
            label='Context window'),
    Setting('sessions.autocompact', 'str', '250k', 'Sessions', 'live',
            'Context size in tokens where a new Claude session compacts itself, like 250k (100k to 1M). Every turn resends '
            'the whole context, so a turn costs more as it grows, though the rate per token stays flat. Without it Claude '
            'compacts only near the window, which on a 1M model is several hundred K. off sets nothing and leaves '
            'Claude\'s own window. Sessions started later pick it up.', check=usage.parse_autocompact,
            label='Auto-compact at'),
    Setting('sessions.autocompact_pm', 'str', 'off', 'Sessions', 'live',
            'The same for a PM session (spawned with the pm workflow). A PM hands off to a new session instead and '
            'compaction drops what it knows of its children, so it is off by default.', check=usage.parse_autocompact,
            label='Auto-compact PM sessions at'),
    Setting('attention.stall_minutes', 'int', 20, 'Attention', 'live',
            'Minutes a working session may go without a hook event, todo change or commit before it shows as '
            'stalled (Check soon). A done child its PM has not killed shows as unreaped after the same time.',
            minimum=1, label='Stalled after (minutes)'),
    Setting('attention.levels', 'str', '', 'Attention', 'live',
            'Reasons moved to another level, like stalled=needs, done=idle. Levels: needs, check, ontrack, idle. '
            'Empty keeps the defaults.', check=parse_attention_levels, label='Level for each reason'),
    Setting('attention.ack_on_view', 'bool', False, 'Attention', 'live',
            'Clear done when I view it: viewing a done session clears it, as before. Off, viewing only marks the '
            'session seen, and it stays in Check soon until you dismiss or snooze it or it gets new work.',
            label='Clear done when I view it'),
    Setting('messages.nudge', 'kinds', None, 'Messages', 'live',
            'Message kinds that interrupt the receiver. Unset uses the built-in set.', choices=MESSAGE_KINDS,
            label='Nudge on these kinds'),
    Setting('messages.nudge_after', 'int', 30, 'Messages', 'live',
            'Seconds an urgent message waits before the nudge.', label='Nudge after (seconds)'),
    Setting('messages.batch_window', 'int', 10, 'Messages', 'live',
            'Seconds to wait after the newest message so a burst gets one nudge.', label='Batch a burst for (seconds)'),
    Setting('messages.waiting_after', 'int', 300, 'Messages', 'live',
            'Seconds a child may wait on a prompt, with nobody typing in it, before the PM is woken.',
            label='Wake PM when a child waits (seconds)'),
    Setting('messages.wake_filter', 'bool', True, 'Messages', 'live',
            'Wake a PM only for decisions: roll finished children up into one wake, time what can wait by the PM\'s '
            'prompt cache and keep other news for the next wake. Off: every digest is sent and done messages wake the PM, as before.',
            label='Wake PM only for decisions'),
    Setting('messages.rollup_after', 'int', 180, 'Messages', 'live',
            'Seconds a finished child waits for others to finish, so they wake the PM once.',
            label='Roll up finished children after (seconds)'),
    Setting('messages.rollup_max', 'int', 900, 'Messages', 'live',
            'Most seconds a finished child waits for others, counted from the first.',
            label='Longest rollup wait (seconds)'),
    Setting('messages.cold_hold', 'int', 1800, 'Messages', 'live',
            'Seconds finished children and merge-ready PRs are held for a PM whose prompt cache has expired. '
            'Questions, blockers and pending prompts still wake it at once.', label='Hold for a cold PM (seconds)'),
    Setting('hooks.session_state', 'bool', True, 'Messages', 'live',
            'On session start, resume and /clear, show the agent its hand-off status and open Needs-me items (a few lines).',
            label='Hand-off status on start'),
    Setting('hooks.needs_notice', 'bool', True, 'Messages', 'live',
            'Tell the agent on its next prompt which of its Needs-me items you ticked or dismissed.',
            label='Needs-me updates'),
    Setting('hooks.context_notice', 'bool', True, 'Messages', 'live',
            'When a session\'s context crosses the sessions.context_warn_tokens or sessions.context_high_tokens level, tell its agent once, '
            'with its cost and, at the high level, to hand off at its next milestone. Only a PM (a session with children) is told: a worker\'s agent auto-compacts.',
            label='Context size notices'),
    Setting('hooks.journal_reminder', 'bool', False, 'Messages', 'live',
            'When an agent finishes a turn after a long stretch with no journal entry, remind it once. Off: it adds a turn.',
            label='Journal reminder'),
    Setting('hooks.journal_after', 'int', 2700, 'Messages', 'live',
            'Seconds without a journal entry before the reminder.', label='Journal reminder after (seconds)'),
    Setting('jira.base_url', 'str', '', 'Work items', 'live',
            'Your Jira site, like https://acme.atlassian.net. Jira keys link to it; without it they show as text.',
            check=parse_url, label='Jira site'),
    Setting('appearance.theme', 'choice', 'graphite', 'Appearance', 'live',
            'Colour theme for browsers that have not chosen their own on the Appearance card: a built-in theme '
            '(graphite, grove, hc) or a custom one from the themes folder of the state directory. system, light and '
            'dark, from before theme modes, still read as graphite following the OS, light or dark.',
            choices=lambda: _theme_choices(), label='Theme'),
    Setting('appearance.mode', 'choice', 'system', 'Appearance', 'live',
            'Light or dark for browsers that have not chosen their own: system follows the OS. A theme with one '
            'mode always uses it.', choices=('system', 'light', 'dark'), label='Mode'),
    Setting('appearance.density', 'choice', 'auto', 'Appearance', 'live',
            'Control size for browsers that have not chosen their own: auto is compact with a mouse on a wide '
            'screen and comfortable on touch.', choices=('auto', 'compact', 'comfortable'), label='Density'),
    Setting('dotfiles.path', 'str', '', 'Dotfiles', 'live',
            'Your dotfiles checkout on the machine or container the gateway runs on, like ~/dev/dotfiles. '
            'Empty turns this off.', check=parse_checkout_path, label='Checkout path'),
    Setting('dotfiles.installer', 'str', 'install.sh', 'Dotfiles', 'live',
            'The script a sync runs after a pull, relative to the checkout. Empty runs none.',
            check=parse_installer_path, label='Installer'),
    Setting('dotfiles.installer_args', 'str', '', 'Dotfiles', 'live',
            'Arguments for the installer, quoted as in a shell.', check=parse_arguments,
            label='Installer arguments'),
    Setting('updates.mode', 'choice', 'notify', 'Updates', 'live',
            'Check for new devbox releases and show them (notify), also install them when nothing is running (auto, '
            'native macOS installs only), or never check (off).', env='DEVBOX_UPDATES_MODE',
            choices=('off', 'notify', 'auto'), label='Updates'),
    Setting('updates.channel', 'choice', 'stable', 'Updates', 'live',
            'Releases to offer: stable only, or pre-releases too.', env='DEVBOX_UPDATES_CHANNEL',
            choices=('stable', 'pre-release'), label='Channel'),
    Setting('updates.check_every', 'str', '6h', 'Updates', 'live',
            'How often to ask GitHub for the latest release, like 30m, 6h or 1d.', env='DEVBOX_UPDATES_CHECK_EVERY',
            check=parse_duration, label='Check every'),
    Setting('updates.window', 'str', '', 'Updates', 'live',
            'Auto mode installs only inside this local time window, like 02:00-05:00. Empty means any idle moment.',
            env='DEVBOX_UPDATES_WINDOW', check=parse_window, label='Install window'),
    Setting('updates.notify_pms', 'bool', False, 'Updates', 'live',
            'After an update, tell top-level PM sessions which version is running.',
            label='Tell PM sessions after an update'),
    Setting('telemetry.enabled', 'bool', False, 'Telemetry', 'live',
            'Send anonymous usage numbers. Off by default. It counts only when [telemetry] locked = true in '
            'config.toml; otherwise the Send switch decides. Hidden: the Telemetry block on the Settings page '
            'sets the Send switch through /api/telemetry/consent.', env='DEVBOX_TELEMETRY', hidden=True,
            label='Send anonymous usage data'),
    Setting('telemetry.push_every', 'choice', '1h', 'Telemetry', 'live',
            'How often a paired gateway sends its numbers.', choices=('1h', '24h'), label='Send every'),
    Setting('telemetry.export_skill_names', 'bool', False, 'Telemetry', 'live',
            'Let the Grafana export name your private skills. Off: it names them other. This install\'s own stats '
            'show them either way, and a push to a collector never names them.',
            label='Skill names in the Grafana export'),
    Setting('secrets.provider', 'choice', 'openbao', 'Secrets', 'restart',
            'The secrets server: OpenBao or HashiCorp Vault. It sets the labels, the CLI the doctor checks '
            'and whether VAULT_ADDR counts.', env='DEVBOX_SECRETS_PROVIDER', choices=('openbao', 'vault'),
            label='Provider'),
    Setting('secrets.addr', 'str', _ambient_secrets_addr, 'Secrets', 'restart',
            'Address of the secrets server, like https://vault.example.com:8200. Empty turns the dashboard '
            'login off. With the vault provider an unset value falls back to VAULT_ADDR.',
            env='DEVBOX_SECRETS_ADDR', aliases=('DEVBOX_BAO_ADDR',), check=parse_url, label='Server address'),
    Setting('secrets.namespace', 'str', _ambient_namespace, 'Secrets', 'restart',
            'Namespace sent as X-Vault-Namespace (Vault Enterprise, HCP Vault, OpenBao namespaces). '
            'Empty means none; an unset value falls back to VAULT_NAMESPACE or BAO_NAMESPACE.',
            env='DEVBOX_SECRETS_NAMESPACE', label='Namespace'),
    Setting('secrets.oidc_role', 'str', 'admin', 'Secrets', 'restart',
            'OIDC role the dashboard login uses.', env='DEVBOX_SECRETS_OIDC_ROLE', aliases=('DEVBOX_BAO_ROLE',),
            check=parse_auth_name, label='OIDC role'),
    Setting('secrets.oidc_mount', 'str', 'oidc', 'Secrets', 'restart',
            'Path the OIDC auth method is mounted at.', env='DEVBOX_SECRETS_OIDC_MOUNT',
            aliases=('DEVBOX_BAO_MOUNT',), check=parse_auth_name, label='OIDC mount path'),
    Setting('secrets.k8s_role', 'str', '', 'Secrets', 'live',
            'Kubernetes auth role bound to devbox\'s service account. devbox bao-elevate logs in with it, and devbox '
            'reads provider keys outside your personal path with it.',
            env='DEVBOX_SECRETS_K8S_ROLE', aliases=('DEVBOX_BAO_K8S_ROLE',), label='Kubernetes role'),
    Setting('secrets.provider_path', 'str', '', 'Secrets', 'live',
            'KV v2 path devbox keeps provider keys at, like secret/devbox/providers. Keys there are read and saved with '
            'the Kubernetes role, so they work without your login, and every session in that pod can read them. '
            'Empty saves a pasted key to your personal path.',
            env='DEVBOX_SECRETS_PROVIDER_PATH', check=parse_kv_path, label='Provider key path'),
    Setting('sessions.layouts', 'json', {}, 'Sessions', 'live',
            'The panes new sessions start with: a layout each for child, PM and hand-started sessions, and your '
            'own layouts.', check=_check_pane_layouts, hidden=True, label='Session layouts'),
    Setting('widgets.layout', 'json', {}, 'Widgets', 'live',
            'Your default widget layout for worker and PM sessions, saved from a session\'s layout menu. '
            'A session\'s own layout overrides it.', check=parse_layout, hidden=True, label='Default widget layout'),
)
BY_KEY = {setting.key: setting for setting in SETTINGS}


def choices_of(setting):
    """The values a choice setting accepts now, or None when this machine can't tell."""
    return setting.choices() if callable(setting.choices) else setting.choices


def _theme_choices():
    """The theme ids on this install, built-in and custom, plus the pre-modes values."""
    ids = themes.ids()
    return None if ids is None else tuple(ids) + themes.LEGACY


def coerce(setting, raw):
    """RAW (a TOML value, an env string or a JSON value) as the setting's type, else ValueError."""
    if setting.type == 'int':
        number = int(raw) if isinstance(raw, str) and raw.strip().isdigit() else raw
        if isinstance(number, bool) or not isinstance(number, int) or number < setting.minimum:
            raise ValueError('%s must be a whole number of at least %d' % (setting.key, setting.minimum))
        return number
    if setting.type == 'bool':
        flag = TRUTH.get(raw.strip().lower()) if isinstance(raw, str) else raw
        if not isinstance(flag, bool):
            raise ValueError('%s must be true or false' % setting.key)
        return flag
    if setting.type == 'kinds':
        items = [part.strip() for part in raw.split(',') if part.strip()] if isinstance(raw, str) else raw
        if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
            raise ValueError('%s must be a list of message kinds' % setting.key)
        unknown = sorted(set(items) - set(MESSAGE_KINDS))
        if unknown:
            raise ValueError('%s: unknown kind %s' % (setting.key, ', '.join(unknown)))
        return items
    if setting.type == 'json':
        try:
            return setting.check(raw)
        except ValueError as exc:
            raise ValueError('%s must be %s' % (setting.key, exc)) from None
    if not isinstance(raw, str) or '\n' in raw or '\0' in raw:
        raise ValueError('%s must be a single line of text' % setting.key)
    value = raw.strip()
    options = choices_of(setting)
    if setting.type == 'choice' and options is not None and value not in options:
        raise ValueError('%s must be one of %s' % (setting.key, ', '.join(options)))
    if setting.check:
        try:
            setting.check(value)
        except ValueError as exc:
            raise ValueError('%s must be %s' % (setting.key, exc)) from None
    return value


def resolve(key, env=None):
    """{key, value, source, env, read_only} with source env, local.toml, config.toml or default."""
    env = os.environ if env is None else env
    setting = BY_KEY[key]
    found = _from_env(setting, env)
    name = found[2] if found else setting.env
    found = found[:2] if found else _from_files(setting)
    value, source = found or (_default(setting, env), 'default')
    return {'key': key, 'value': value, 'source': source, 'env': name, 'read_only': source == 'env'}


def get(key, env=None):
    return resolve(key, env)['value']


def _from_env(setting, env):
    """(value, 'env', variable) from the first of env and its aliases holding a usable value."""
    for name in _env_names(setting):
        raw = env.get(name) or ''
        usable = _usable(setting, raw, 'env') if raw.strip() else None
        if usable:
            return (*usable, name)
    return None


def _env_names(setting):
    return ((setting.env,) if setting.env else ()) + setting.aliases


def _from_files(setting):
    """The first file whose value is usable: a bad local.toml value lets config.toml show through."""
    for raw, file in user_config.lookup(setting.table, setting.name):
        usable = _usable(setting, raw, file)
        if usable:
            return usable
    return None


def _usable(setting, raw, source):
    """(value, source), or None for a value of the wrong type: ignored like a broken file, never an error."""
    try:
        return coerce(setting, raw), source
    except ValueError:
        return None


def _default(setting, env):
    return setting.default(env) if callable(setting.default) else setting.default


def describe(env=None):
    """Every setting, grouped by section, for GET /api/settings."""
    sections = {}
    for setting in SETTINGS:
        if setting.hidden:
            continue
        field = {**resolve(setting.key, env), 'type': setting.type, 'apply': setting.apply, 'label': setting.label,
                 'description': setting.description, 'choices': list(choices_of(setting) or ())}
        sections.setdefault(setting.section, []).append(field)
    return [{'name': name, 'settings': fields} for name, fields in sections.items()]


def hidden_values(env=None):
    """{key: value} of the settings the Settings page doesn't show, for the controls that edit them."""
    return {setting.key: get(setting.key, env) for setting in SETTINGS if setting.hidden}


_WRITES = threading.Lock()  # the gateway runs updates in separate threads


def update(changes, env=None):
    """Validate CHANGES ({key: value, or None to go back to the default}) and write local.toml.

    All or nothing. Returns the keys that need a gateway restart to take effect.
    """
    with _WRITES:  # the whole read, merge and write, so two saves can't both start from the same layout
        env = os.environ if env is None else env
        tables = {}
        for key, raw in changes.items():
            if key not in BY_KEY:
                raise ValueError('Unknown setting: %s' % key)
            setting = BY_KEY[key]
            if key == 'telemetry.enabled':
                raise ValueError('telemetry.enabled is set in config.toml or DEVBOX_TELEMETRY; the Send switch is /api/telemetry/consent')
            if setting.table == 'telemetry' and telemetry_locked():
                raise ValueError('%s is locked by [telemetry] locked in config.toml' % key)
            if resolve(key, env)['read_only']:
                raise ValueError('%s is set by %s; change it where that is set' % (key, resolve(key, env)['env']))
            if key == 'widgets.layout' and isinstance(raw, dict):
                raw = _merged_layout(get(key, env), raw)
            tables.setdefault(setting.table, {})[setting.name] = None if raw is None else _stored(setting, coerce(setting, raw))
        user_config.write_local(tables)
        return [key for key in changes if BY_KEY[key].apply == 'restart']


def telemetry_locked():
    """True when config.toml, never local.toml, sets [telemetry] locked = true: a managed machine's choice is final."""
    return any(file == 'config.toml' and raw is True for raw, file in user_config.lookup('telemetry', 'locked'))


def _stored(setting, value):
    """VALUE as local.toml holds it: a json setting is one line of JSON text, which the TOML writer can keep."""
    return json.dumps(value, separators=(',', ':')) if setting.type == 'json' else value


def _merged_layout(current, patch):
    """CURRENT with the levels in PATCH replaced, or removed for null, so saving the worker default
    from one device doesn't undo the PM default saved from another."""
    merged = {**current, **patch}
    return {level: fields for level, fields in merged.items() if fields is not None}
