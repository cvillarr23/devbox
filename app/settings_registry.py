"""Typed registry of the gateway-wide settings the dashboard shows and edits.

Each setting resolves env > local.toml > config.toml > default, and reports which one
supplied the value. A value set by env is read-only: the UI never writes over it.
Writes go to local.toml only, never to a tracked config.toml.
"""
import os
import re
from dataclasses import dataclass

import user_config

# Same kinds as messages.URGENT; test_settings_registry keeps the two in step.
MESSAGE_KINDS = ('question', 'blocker', 'contract', 'review', 'github', 'update', 'done')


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
    choices: tuple = ()
    minimum: int = 0
    check: object = None  # for a str: a function returning the parsed value or raising ValueError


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


def _native_default(native, other):
    return lambda env: native if env.get('DEVBOX_NATIVE') else other


SETTINGS = (
    Setting('general.default_environment', 'str', '', 'General', 'restart',
            'Environment new top-level sessions start in. Empty means local.', env='DEVBOX_DEFAULT_ENVIRONMENT'),
    Setting('general.workspace', 'str', '/workspace', 'General', 'live',
            'Directory a new session starts in when none is given.', env='DEVBOX_WORKSPACE'),
    Setting('general.open_target', 'choice', _native_default('local', 'auto'), 'General', 'live',
            'Where links opened by a session go: auto, the gateway machine (local) or the viewer (remote). '
            'Sessions started later pick it up.', env='DEVBOX_OPEN_TARGET', choices=('auto', 'local', 'remote')),
    Setting('general.login_days', 'int', _native_default(365, 0), 'General', 'live',
            'Days the dashboard login cookie lasts; 0 until the browser quits. Takes effect at the next login.',
            env='DEVBOX_LOGIN_DAYS'),
    Setting('agents.claude_remote_control', 'bool', True, 'Agents', 'restart',
            'Turn on Claude remote control in the local home at each start, only when its key is absent. '
            'Each environment can override this in environments.yaml.', env='DEVBOX_CLAUDE_REMOTE_CONTROL'),
    Setting('agents.claude_in_chrome', 'bool', True, 'Agents', 'restart',
            'Turn on Claude in Chrome in the local home at each start, only when its key is absent. '
            'Each environment can override this in environments.yaml.', env='DEVBOX_CLAUDE_IN_CHROME'),
    Setting('messages.nudge', 'kinds', None, 'Messages', 'live',
            'Message kinds that interrupt the receiver. Unset uses the built-in set.', choices=MESSAGE_KINDS),
    Setting('messages.nudge_after', 'int', 30, 'Messages', 'live',
            'Seconds an urgent message waits before the nudge.'),
    Setting('messages.batch_window', 'int', 10, 'Messages', 'live',
            'Seconds to wait after the newest message so a burst gets one nudge.'),
    Setting('updates.mode', 'choice', 'notify', 'Updates', 'live',
            'Check for new devbox releases and show them (notify), also install them when nothing is running (auto, '
            'native macOS installs only), or never check (off).', env='DEVBOX_UPDATES_MODE',
            choices=('off', 'notify', 'auto')),
    Setting('updates.channel', 'choice', 'stable', 'Updates', 'live',
            'Releases to offer: stable only, or pre-releases too.', env='DEVBOX_UPDATES_CHANNEL',
            choices=('stable', 'pre-release')),
    Setting('updates.check_every', 'str', '6h', 'Updates', 'live',
            'How often to ask GitHub for the latest release, like 30m, 6h or 1d.', env='DEVBOX_UPDATES_CHECK_EVERY',
            check=parse_duration),
    Setting('updates.window', 'str', '', 'Updates', 'live',
            'Auto mode installs only inside this local time window, like 02:00-05:00. Empty means any idle moment.',
            env='DEVBOX_UPDATES_WINDOW', check=parse_window),
    Setting('updates.notify_pms', 'bool', False, 'Updates', 'live',
            'After an update, tell top-level PM sessions which version is running.'),
)
BY_KEY = {setting.key: setting for setting in SETTINGS}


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
    if not isinstance(raw, str) or '\n' in raw or '\0' in raw:
        raise ValueError('%s must be a single line of text' % setting.key)
    value = raw.strip()
    if setting.type == 'choice' and value not in setting.choices:
        raise ValueError('%s must be one of %s' % (setting.key, ', '.join(setting.choices)))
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
    found = _from_env(setting, env) or _from_files(setting)
    value, source = found or (_default(setting, env), 'default')
    return {'key': key, 'value': value, 'source': source, 'env': setting.env, 'read_only': source == 'env'}


def get(key, env=None):
    return resolve(key, env)['value']


def _from_env(setting, env):
    raw = (env.get(setting.env) or '') if setting.env else ''
    return _usable(setting, raw, 'env') if raw.strip() else None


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
        field = {**resolve(setting.key, env), 'type': setting.type, 'apply': setting.apply,
                 'description': setting.description, 'choices': list(setting.choices)}
        sections.setdefault(setting.section, []).append(field)
    return [{'name': name, 'settings': fields} for name, fields in sections.items()]


def update(changes, env=None):
    """Validate CHANGES ({key: value, or None to go back to the default}) and write local.toml.

    All or nothing. Returns the keys that need a gateway restart to take effect.
    """
    env = os.environ if env is None else env
    tables = {}
    for key, raw in changes.items():
        if key not in BY_KEY:
            raise ValueError('Unknown setting: %s' % key)
        setting = BY_KEY[key]
        if resolve(key, env)['read_only']:
            raise ValueError('%s is set by %s; change it where that is set' % (key, setting.env))
        tables.setdefault(setting.table, {})[setting.name] = None if raw is None else coerce(setting, raw)
    user_config.write_local(tables)
    return [key for key in changes if BY_KEY[key].apply == 'restart']
