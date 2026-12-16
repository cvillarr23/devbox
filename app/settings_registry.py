"""Typed registry of the gateway-wide settings the dashboard shows and edits.

Each setting resolves env > local.toml > config.toml > default, and reports which one
supplied the value. A value set by env is read-only: the UI never writes over it.
Writes go to local.toml only, never to a tracked config.toml.
"""
import os
from dataclasses import dataclass

import user_config

# Same kinds as messages.URGENT; test_settings_registry keeps the two in step.
MESSAGE_KINDS = ('question', 'blocker', 'contract', 'review', 'github', 'update', 'done')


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

    @property
    def table(self):
        return self.key.partition('.')[0]

    @property
    def name(self):
        return self.key.partition('.')[2]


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
    Setting('messages.nudge', 'kinds', None, 'Messages', 'live',
            'Message kinds that interrupt the receiver. Unset uses the built-in set.'),
    Setting('messages.nudge_after', 'int', 30, 'Messages', 'live',
            'Seconds an urgent message waits before the nudge.'),
    Setting('messages.batch_window', 'int', 10, 'Messages', 'live',
            'Seconds to wait after the newest message so a burst gets one nudge.'),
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
        flag = {'true': True, 'false': False}.get(raw.strip().lower()) if isinstance(raw, str) else raw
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
