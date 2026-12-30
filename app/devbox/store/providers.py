"""Named model providers: the [providers.<id>] tables in config.toml and local.toml.

A provider says where Claude Code (`anthropic_url`) or Codex (`responses_url`) sends its requests,
and holds a reference to its key, never the key itself: `bao:<path>#<field>`, `env:<VAR>`,
`keychain:<service>` or `none`. This module parses and stores references. devbox.secrets.key_ref resolves them.

The API the spawn, model-list and Settings code build on: load(), get(id), parse_ref(ref),
personal_ref(id), own_ref(id), PRESETS and ID. See docs/reference/providers.md.
"""
import hashlib
import json
import math
import re
import threading

from devbox import usage
from devbox.store import settings_registry, user_config

ID = re.compile(r'^[a-z0-9][a-z0-9_-]{0,63}$')
# Not a provider id: `--provider plan` starts a session on the Claude plan, over an environment's default_provider.
PLAN = 'plan'
FIELDS = ('label', 'anthropic_url', 'responses_url', 'key', 'models', 'model', 'small_model', 'context',
          'autocompact', 'limit_usd', 'limit_period', 'auto_max_cost', 'auto_min_score', 'auto_min_gain',
          'auto_never', 'auto_claude')
URL_FIELDS = ('anthropic_url', 'responses_url')
TEXT_FIELDS = ('label', 'model', 'small_model')
# Where a provider's model list comes from; empty means the Model field is free text.
SOURCES = ('openrouter', 'opencode', 'ollama', 'generic')
# The periods a spending limit can cover, and the sources whose spend devbox can read (runtime.spend_sources).
LIMIT_PERIODS = ('daily', 'weekly', 'monthly')
LIMIT_SOURCES = ('openrouter',)
# `--model auto`, or as a provider's model: devbox picks a low-cost model when a session starts
# (runtime.model_choice). Only for sources whose list has prices and benchmark scores.
AUTO = 'auto'
AUTO_SOURCES = ('openrouter',)
AUTO_FIELDS = ('auto_max_cost', 'auto_min_score', 'auto_min_gain', 'auto_never', 'auto_claude')
# What Add provider fills in. `env` is the variable name a reference to the gateway's environment usually uses.
PRESETS = {
    'opencode-go': {'label': 'OpenCode Go', 'anthropic_url': 'https://opencode.ai/inference/go/anthropic',
                    'models': 'opencode', 'env': 'OPENCODE_API_KEY'},
    'opencode': {'label': 'OpenCode', 'anthropic_url': 'https://opencode.ai/inference/anthropic',
                 'responses_url': 'https://opencode.ai/inference/openai/v1', 'models': 'opencode',
                 'env': 'OPENCODE_API_KEY'},
    'openrouter': {'label': 'OpenRouter', 'anthropic_url': 'https://openrouter.ai/api', 'models': 'openrouter',
                   'autocompact': '500k', 'env': 'OPENROUTER_API_KEY'},
    'ollama': {'label': 'Ollama', 'anthropic_url': 'http://localhost:11434', 'key': 'none', 'models': 'ollama'},
    'generic': {'label': 'Other compatible URL', 'models': 'generic'},
}
# The user's own subtree in OpenBao or Vault, filled in from token lookup-self when the reference is used.
ENTITY = '{entity}'
PERSONAL_PATH = 'secret/users/' + ENTITY + '/devbox/providers/%s'
PERSONAL_FIELD = 'api_key'
REF_FORMS = 'bao:<path>#<field>, env:<VAR>, keychain:<service> or none'

_ENV_VAR = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,127}')
_PATH_PART = re.compile(r'[A-Za-z0-9_.-]{1,128}')
_FIELD = re.compile(r'[A-Za-z0-9_.-]{1,128}')
_MODEL_ID = re.compile(r'[^\s,]{1,200}')
_writing = threading.Lock()  # a version check and its write, one at a time


class Conflict(Exception):
    """A write built on a listing that changed since it was read."""

    def __init__(self):
        super().__init__('Providers changed since this page loaded; reload and try again')


def parse_ref(ref):
    """('bao', path, field), ('env', var), ('keychain', service) or ('none',); None for no key yet.

    Anything else is a ValueError that never echoes the text: a key pasted into the
    reference field must not end up in an error message or a log.
    """
    if ref in (None, ''):
        return None
    if ref == 'none':
        return ('none',)
    kind, _, rest = ref.partition(':') if isinstance(ref, str) else ('', '', '')
    if kind == 'env' and _ENV_VAR.fullmatch(rest):
        return ('env', rest)
    if kind == 'keychain' and _PATH_PART.fullmatch(rest):
        return ('keychain', rest)
    if kind == 'bao' and _bao_ref(rest):
        path, _, field = rest.partition('#')
        return ('bao', path, field)
    raise ValueError('a key reference is %s (the value is not shown in case it is a key)' % REF_FORMS)


def _bao_ref(rest):
    """A KV path of at least a mount and a name, then #field. Parts go into an API path, so no "..", no empty ones."""
    path, hashed, field = rest.partition('#')
    parts = path.split('/')
    return (hashed and _FIELD.fullmatch(field) and len(parts) >= 2
            and all(part == ENTITY or (_PATH_PART.fullmatch(part) and part not in ('.', '..')) for part in parts))


def personal_ref(ident):
    """The reference a key pasted into Settings is saved under: the user's own path, whoever they are."""
    return 'bao:%s#%s' % (PERSONAL_PATH % ident, PERSONAL_FIELD)


def own_path():
    """devbox's own KV path for provider keys, which it reads with its service account; '' when not set."""
    return settings_registry.get('secrets.provider_path')


def own_ref(ident, path=None):
    """The reference to IDENT's key under devbox's own path (PATH, else the setting); '' without one."""
    path = own_path() if path is None else path
    return 'bao:%s/%s#%s' % (path, ident, PERSONAL_FIELD) if path else ''


def is_own(ref, path=None):
    """Whether REF is a key under devbox's own path (PATH, else the setting)."""
    path = own_path() if path is None else path
    return bool(path) and (ref or '').startswith('bao:%s/' % path)


def same_key(ident, one, other):
    """Whether two references name provider IDENT's same key. Moving a key from the personal path to devbox's own
    changes only where it is kept, so a session started before the move goes on. Without an own path no key can have moved."""
    one, other, own = one or '', other or '', own_ref(ident)
    return one == other or (bool(own) and {one, other} == {personal_ref(ident), own})


def keychain_service(ident):
    """The macOS Keychain service a key pasted into Settings is saved under."""
    return 'devbox-%s' % ident


def validate(ident, config):
    """The fields devbox reads, checked; blank ones are dropped, so the file holds only what was set."""
    if not isinstance(ident, str) or not ID.fullmatch(ident) or not isinstance(config, dict):
        raise ValueError('A provider id is 1 to 64 lowercase letters, digits, "-" and "_", and its configuration an object')
    if ident == PLAN:
        raise ValueError('%s is reserved: --provider %s means the Claude plan' % (PLAN, PLAN))
    kept = {name: config[name] for name in FIELDS if config.get(name) not in (None, '')}
    for name in TEXT_FIELDS:
        _check_text(ident, name, kept.get(name, ''))
    for name in URL_FIELDS:
        kept.update(_checked_url(ident, name, kept.get(name, '')))
    if not any(name in kept for name in URL_FIELDS):
        raise ValueError('%s: needs anthropic_url (for Claude Code) or responses_url (for Codex)' % ident)
    parse_ref(kept.get('key'))
    if kept.get('models', SOURCES[0]) not in SOURCES:
        raise ValueError('%s: models is one of %s, or empty' % (ident, ', '.join(SOURCES)))
    context = kept.get('context', 1)
    if isinstance(context, bool) or not isinstance(context, int) or context < 1:
        raise ValueError('%s: context is a positive number of tokens' % ident)
    _check_autocompact(ident, kept)
    _check_limit(ident, kept)
    return _checked_choice(ident, kept)


def _check_autocompact(ident, kept):
    """A provider's auto-compact value uses the session setting's format and parser."""
    if 'autocompact' not in kept:
        return
    try:
        usage.parse_autocompact(kept['autocompact'])
    except ValueError as exc:
        raise ValueError('%s: autocompact is %s' % (ident, exc)) from None


def _check_limit(ident, kept):
    """A spending limit is an amount and a period together, on a provider whose spend devbox can read."""
    amount, period = kept.get('limit_usd'), kept.get('limit_period')
    if amount is None and period is None:
        return
    if amount is None or period is None:
        raise ValueError('%s: a spending limit needs both limit_usd and limit_period' % ident)
    if not _positive_amount(amount):
        raise ValueError('%s: limit_usd is an amount in USD above 0' % ident)
    if period not in LIMIT_PERIODS:
        raise ValueError('%s: limit_period is one of %s' % (ident, ', '.join(LIMIT_PERIODS)))
    if kept.get('models') not in LIMIT_SOURCES:
        raise ValueError('%s: a spending limit needs models = "openrouter", the only spend devbox can read' % ident)


def _checked_choice(ident, kept):
    """KEPT with its automatic model choice checked, and an empty auto_never or a false auto_claude (the
    defaults) dropped."""
    if kept.get('small_model') == AUTO:
        raise ValueError('%s: small_model is a model id; leave it empty to follow the picked model' % ident)
    _check_choice_limits(ident, kept)
    kept = {name: value for name, value in kept.items() if name not in AUTO_FIELDS or not (value is False or value == [])}
    if (kept.get('model') == AUTO or any(name in kept for name in AUTO_FIELDS)) and not can_choose(kept):
        raise ValueError('%s: an automatic model needs models = "openrouter", the only list with prices and scores' % ident)
    return kept


def _check_choice_limits(ident, kept):
    if not _positive_amount(kept.get('auto_max_cost', 1)):
        raise ValueError('%s: auto_max_cost is an amount in USD above 0' % ident)
    for name in ('auto_min_score', 'auto_min_gain'):
        value = kept.get(name, 0)
        if not _is_number(value) or value < 0:
            raise ValueError('%s: %s is a number of points, 0 or more' % (ident, name))
    if not _is_model_ids(kept.get('auto_never', [])):
        raise ValueError('%s: auto_never is a list of model ids' % ident)
    if not isinstance(kept.get('auto_claude', False), bool):
        raise ValueError('%s: auto_claude is true or false' % ident)


def _is_model_ids(value):
    return isinstance(value, list) and all(isinstance(m, str) and _MODEL_ID.fullmatch(m) for m in value)


def can_choose(config):
    """Whether devbox can pick a model on the provider with entry CONFIG."""
    return config.get('models') in AUTO_SOURCES


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _positive_amount(value):
    return _is_number(value) and value > 0


def _check_text(ident, name, value):
    if not isinstance(value, str) or len(value) > 200 or any(c in value for c in '\n\r\0'):
        raise ValueError('%s: %s is one line of up to 200 characters' % (ident, name))


def _checked_url(ident, name, value):
    if not value:
        return {}
    try:
        return {name: settings_registry.parse_url(value if isinstance(value, str) else '-')}
    except ValueError:
        raise ValueError('%s: %s is an http(s) URL' % (ident, name)) from None


def load():
    """Every valid provider by id. A local.toml entry replaces config.toml's entry of the same id whole.
    An invalid entry is left out here and shown with its error by describe()."""
    found = {}
    for ident, config in user_config.section('providers').items():
        try:
            found[ident] = validate(ident, config)
        except ValueError:
            continue
    return found


def get(ident):
    """One provider with its fallbacks filled in (label: the id, small_model: model), or None."""
    config = load().get(ident)
    if config is None:
        return None
    return {**config, 'label': config.get('label') or ident, 'small_model': config.get('small_model') or config.get('model')}


def describe():
    """The Settings page's listing: each provider's stored fields, the file it comes from, any
    error, and the version a write sends back as base_version."""
    section = user_config.section('providers')
    rows = [_row(ident, config) for ident, config in section.items()]
    return {'providers': rows, 'version': _version(section)}


def _row(ident, config):
    files = [name for _, name in user_config.lookup('providers', ident)]
    row = {'id': ident, 'config': config if isinstance(config, dict) else {},
           'source': 'dashboard' if files[:1] == ['local.toml'] else 'config file', 'shadows': len(files) > 1}
    try:
        validate(ident, config)
    except ValueError as exc:
        row['error'] = str(exc)
    return row


def _version(section):
    return hashlib.sha256(json.dumps(section, sort_keys=True, default=str).encode()).hexdigest()[:16]


def save(ident, config, base_version=None):
    """Add or replace IDENT in local.toml. With base_version, refuses (Conflict) when the listing has changed."""
    config = validate(ident, config)
    with _writing:
        check_version(base_version)
        user_config.write_local({'providers': {ident: config}})


def remove(ident, base_version=None):
    """Drop IDENT from local.toml; one of the same id in config.toml shows through again."""
    with _writing:
        check_version(base_version)
        files = [name for _, name in user_config.lookup('providers', ident)]
        if 'local.toml' not in files:
            where = ' (it is set in config.toml)' if files else ''
            raise ValueError('%s is not a provider added in the dashboard%s' % (ident, where))
        user_config.write_local({'providers': {ident: None}})


def check_version(base_version):
    """Conflict when BASE_VERSION is given and the listing has changed since."""
    if base_version is not None and base_version != _version(user_config.section('providers')):
        raise Conflict()
