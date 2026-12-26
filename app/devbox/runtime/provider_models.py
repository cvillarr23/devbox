"""A provider's model list, fetched by the gateway and cached for ten minutes per provider.

The New session and New child forms fill their Model field from it, the spawn takes the model's context
for the compaction window, and the usage chip its window and prices. Only models that can call tools are
listed, each with {id, context, price_in, price_out, price_read, protocol}: prices are USD per million
tokens, None when the source has none, and `protocol` is how the provider serves the model (`responses`
for Codex, anything else for Claude Code). The sources devbox knows by name list their models without a
key, and none is sent to them. A `generic` URL that answers 401 or 403 is asked once more with the
provider's key, which is never cached, logged or returned. Gateway only. See docs/reference/providers.md.
"""
import asyncio
import ipaddress
import time
from urllib.parse import urlsplit

import aiohttp

from devbox.runtime import spawn
from devbox.secrets import key_ref
from devbox.store import providers

TTL = 600  # seconds a fetched list is served from the cache
TIMEOUT = 10  # seconds one fetch may take in all, Ollama's per-model reads included
OLLAMA_SHOWS = 4  # Ollama /api/show reads at a time
BILLING = ('per_token', 'subscription', 'none')
# OpenCode's entries say what they are; only chat models run an agent.
OPENCODE_CHAT = 'chat'
# The statuses that mean a generic list wants a key.
NEEDS_KEY = (401, 403)

_cache = {}  # fingerprint -> (fetched at, result)
_inflight = {}  # fingerprint -> task fetching it


def _now():
    return time.monotonic()


async def list_models(ident, timeout=TIMEOUT, login_remote=None):
    """{models, billing, source, free_text, error?} for provider IDENT, from the cache when it is fresh.
    A failure is not cached, so the next call (the form's Retry) asks again. A KeyError for an unknown id.
    LOGIN_REMOTE names the environment the OpenBao or Vault login lives in, when it isn't the gateway."""
    config = providers.load().get(ident)
    if config is None:
        raise KeyError('Unknown provider %s' % ident)
    key = _fingerprint(ident, config)
    hit = _fresh_hit(ident, config)
    if hit:
        return hit[1]
    task = _inflight.get(key)
    if task is None:
        task = asyncio.ensure_future(_fetch(config, timeout, login_remote))
        _inflight[key] = task
        task.add_done_callback(lambda _t: _inflight.pop(key, None))
    result = await asyncio.shield(task)
    if 'error' not in result:
        _cache[key] = (_now(), result)
    return result


def cached(ident, config, model):
    """The cached entry for MODEL on provider IDENT (its Settings entry CONFIG) with the provider's billing, or
    None. Never fetches: the status hub calls it from its worker thread."""
    hit = _fresh_hit(ident, config)
    entry = next((m for m in hit[1]['models'] if m['id'] == model), None) if hit else None
    return {**entry, 'billing': hit[1]['billing']} if entry else None


def fresh(ident, config):
    """Whether IDENT (Settings entry CONFIG) has a list in the cache that is still fresh."""
    return _fresh_hit(ident, config) is not None


def _fresh_hit(ident, config):
    hit = _cache.get(_fingerprint(ident, config)) if config else None
    return hit if hit and _now() - hit[0] < TTL else None


async def context_of(ident, model, timeout, login_remote=None):
    """MODEL's context on provider IDENT in tokens, or None when the list doesn't give one in TIMEOUT seconds."""
    try:
        result = await asyncio.wait_for(list_models(ident, timeout, login_remote), timeout)
    except (asyncio.TimeoutError, KeyError):
        return None
    return next((m['context'] for m in result['models'] if m['id'] == model), None)


def for_agent(result, agent):
    """RESULT with only the models AGENT can run: Codex speaks Responses, Claude Code everything else."""
    keep = (lambda m: m['protocol'] == 'responses') if agent == 'codex' else (lambda m: m['protocol'] != 'responses')
    return {**result, 'models': [m for m in result['models'] if keep(m)]}


def loopback(config):
    """Whether CONFIG's URLs point at the machine they are used on, which a remote target's sessions don't share
    with the gateway."""
    for url in (config.get('anthropic_url'), config.get('responses_url')):
        host = urlsplit(url or '').hostname or ''
        if host == 'localhost' or host.endswith('.localhost') or _loopback_ip(host):
            return True
    return False


def _loopback_ip(host):
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def free_text(config, reason):
    """The answer for a provider whose list can't be read: the Model field takes any text."""
    return {'models': [], 'billing': billing(config), 'source': config.get('models') or '', 'free_text': True,
            'reason': reason}


def billing(config):
    """How the provider charges: per token (OpenRouter, OpenCode pay-as-you-go), by subscription (OpenCode Go),
    or not at all as far as devbox knows (Ollama, a generic URL)."""
    source = config.get('models') or ''
    if source == 'opencode':
        return 'subscription' if '/go/' in (config.get('anthropic_url') or '') + '/' else 'per_token'
    return 'per_token' if source == 'openrouter' else 'none'


def _fingerprint(ident, config):
    return (ident, config.get('anthropic_url'), config.get('responses_url'), config.get('models'), config.get('key'))


async def _fetch(config, timeout, login_remote):
    source = config.get('models') or ''
    if source not in FETCHERS:
        return free_text(config, 'This provider has no model list')
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as http:
            models = await asyncio.wait_for(FETCHERS[source](http, config, login_remote), timeout)
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError) as exc:
        return {**free_text(config, ''), 'error': 'Could not read the model list: %s' % (_reason(exc))}
    models = sorted(models, key=lambda m: m['id'])
    return {'models': models, 'billing': billing(config), 'source': source, 'free_text': not models}


def _reason(exc):
    if isinstance(exc, asyncio.TimeoutError):
        return 'timed out'
    if isinstance(exc, aiohttp.ClientResponseError):
        return 'HTTP %d' % exc.status
    if isinstance(exc, aiohttp.ClientConnectorError):
        return 'could not connect to %s:%s' % (exc.host, exc.port)
    return str(exc) or type(exc).__name__


async def _get_json(http, url, **kwargs):
    method = http.post if 'json' in kwargs else http.get
    async with method(url, raise_for_status=True, **kwargs) as response:
        return await response.json(content_type=None)


def _base(config):
    return (config.get('anthropic_url') or config.get('responses_url') or '').rstrip('/')


async def _fetch_openrouter(http, config, _login_remote):
    parts = urlsplit(_base(config))
    return openrouter(await _get_json(http, '%s://%s/api/v1/models' % (parts.scheme, parts.netloc)))


async def _fetch_opencode(http, config, _login_remote):
    base = _base(config)
    base = base[:-len('/anthropic')] if base.endswith('/anthropic') else base
    return opencode(await _get_json(http, base + '/v1/models'))


async def _fetch_ollama(http, config, _login_remote):
    base = _base(config)
    names = ollama_names(await _get_json(http, base + '/api/tags'))
    gate = asyncio.Semaphore(OLLAMA_SHOWS)

    async def show(name):
        async with gate:
            return ollama_model(name, await _get_json(http, base + '/api/show', json={'model': name}))

    return [m for m in await asyncio.gather(*(show(n) for n in names)) if m]


async def _fetch_generic(http, config, login_remote):
    url = _base(config) + '/v1/models'
    try:
        reply = await _get_json(http, url)
    except aiohttp.ClientResponseError as exc:
        if exc.status not in NEEDS_KEY or config.get('key') in (None, '', 'none'):
            raise
        key = await _key(config['key'], login_remote, exc.status)
        reply = await _get_with_key(http, url, key)
    return generic(reply)


async def _key(ref, login_remote, status):
    """The key REF points at, read as a spawn reads it. A ValueError says why the list stays refused with STATUS."""
    if ref.startswith('bao:') and login_remote:
        raise ValueError("HTTP %d, and the gateway can't read %s: its login is on %s" % (status, ref, login_remote))
    try:
        return await asyncio.to_thread(spawn.provider_key, {'key_ref': ref})
    except key_ref.KeyRefError as exc:
        raise ValueError('HTTP %d, and %s' % (status, exc)) from None


async def _get_with_key(http, url, key):
    """The reply to URL asked with KEY. The errors are replaced, not passed on: aiohttp's carry the request's
    headers, and a header it can't encode is quoted in the message."""
    try:
        return await _get_json(http, url, headers={'Authorization': 'Bearer ' + key})
    except aiohttp.ClientResponseError as exc:
        raise ValueError("HTTP %d with the provider's key" % exc.status) from None
    except (aiohttp.ClientError, ValueError) as exc:
        raise ValueError("%s with the provider's key" % type(exc).__name__) from None


FETCHERS = {'openrouter': _fetch_openrouter, 'opencode': _fetch_opencode, 'ollama': _fetch_ollama,
            'generic': _fetch_generic}


# --- parsers: one per source, each from the reply's JSON to model entries ----------------------------

def _entry(ident, context=None, price_in=None, price_out=None, price_read=None, protocol='messages'):
    return {'id': ident, 'context': context, 'price_in': price_in, 'price_out': price_out, 'price_read': price_read,
            'protocol': protocol}


def _items(reply):
    data = reply.get('data') if isinstance(reply, dict) else reply
    if not isinstance(data, list):
        raise ValueError('the reply has no model list')
    return [m for m in data if isinstance(m, dict) and isinstance(m.get('id'), str) and m['id']]


def _count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _per_million(value, scale=1.0):
    """A price as the source writes it (a number or a numeric string) times SCALE, or None."""
    try:
        price = float(value) * scale
    except (TypeError, ValueError):
        return None
    return round(price, 6) if price >= 0 else None


def openrouter(reply):
    """OpenRouter /api/v1/models: tool support in supported_parameters, prices per token. A model OpenRouter
    serves without its Messages endpoint can't run in Claude Code, so it is left out."""
    found = []
    for m in _items(reply):
        if 'tools' not in (m.get('supported_parameters') or []) or not _openrouter_messages(m):
            continue
        pricing = m.get('pricing') if isinstance(m.get('pricing'), dict) else {}
        found.append(_entry(m['id'], _count(m.get('context_length')), _per_million(pricing.get('prompt'), 1e6),
                            _per_million(pricing.get('completion'), 1e6),
                            _per_million(pricing.get('input_cache_read'), 1e6)))
    return found


def _openrouter_messages(model):
    endpoints = model.get('endpoints')
    return not isinstance(endpoints, list) or any(str(e).endswith('/messages') for e in endpoints)


def opencode(reply):
    """OpenCode /inference[/go]/v1/models: chat models with capabilities.tools.supported, prices per 1M, and
    the `api` table naming the protocols that serve each one."""
    found = []
    for m in _items(reply):
        tools = ((m.get('capabilities') or {}).get('tools') or {}) if isinstance(m.get('capabilities'), dict) else {}
        if m.get('type', OPENCODE_CHAT) != OPENCODE_CHAT or not (isinstance(tools, dict) and tools.get('supported')):
            continue
        text = (m.get('cost') or {}).get('text') if isinstance(m.get('cost'), dict) else None
        text = text if isinstance(text, dict) else {}
        inp = text.get('input') if isinstance(text.get('input'), dict) else {}
        out = text.get('output') if isinstance(text.get('output'), dict) else {}
        cache = inp.get('cache') if isinstance(inp.get('cache'), dict) else {}
        found.append(_entry(m['id'], _count((m.get('limit') or {}).get('context') if isinstance(m.get('limit'), dict) else None),
                            _per_million(inp.get('price')), _per_million(out.get('price')),
                            _per_million(cache.get('read')), _opencode_protocol(m)))
    return found


def _opencode_protocol(model):
    api = model.get('api') if isinstance(model.get('api'), dict) else {}
    if 'responses' in api:
        return 'responses'
    return model.get('recommended_api') or next(iter(api), 'chat-completions')


def ollama_names(reply):
    """The model names Ollama /api/tags lists."""
    models = reply.get('models') if isinstance(reply, dict) else None
    if not isinstance(models, list):
        raise ValueError('the reply has no model list')
    return [m['name'] for m in models if isinstance(m, dict) and isinstance(m.get('name'), str) and m['name']]


def ollama_model(name, show):
    """NAME's entry from its Ollama /api/show reply, or None when it can't call tools. The context is the
    model's own maximum (`<family>.context_length`); a smaller num_ctx is the Settings context's to say."""
    if not isinstance(show, dict) or 'tools' not in (show.get('capabilities') or []):
        return None
    info = show.get('model_info') if isinstance(show.get('model_info'), dict) else {}
    context = next((_count(v) for k, v in info.items() if k.endswith('.context_length') and _count(v)), None)
    return _entry(name, context)


def generic(reply):
    """A generic /v1/models: ids only. It says nothing about tools, so every model is listed."""
    return [_entry(m['id']) for m in _items(reply)]
