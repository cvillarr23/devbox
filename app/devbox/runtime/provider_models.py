"""A provider's model list, fetched by the gateway and cached for ten minutes per provider.

The New session and New child forms fill their Model field from it, the spawn takes the model's context
for the compaction window, and the usage chip its window and prices. Only models that can call tools are
listed, each with {id, context, price_in, price_out, price_read, protocol}: prices are USD per million
tokens, None when the source has none, and `protocol` is how the provider serves the model (`responses`
for Codex, anything else for Claude Code). The sources devbox knows by name list their models without a
key, and none is sent to them here (account_models asks OpenRouter with one). A `generic` URL that answers 401 or 403 is asked once more with the
provider's key, which is never cached, logged or returned. A provider on a remote target's localhost is read by
that target's helper (a Target) and cached for it alone. Gateway only; model_sources holds what the helper shares.
See docs/reference/providers.md.
"""
import asyncio
import json
import time

import aiohttp

from devbox.runtime import spawn
from devbox.runtime.model_sources import (NEEDS_KEY, OLLAMA_SHOWS, TIMEOUT, base_url, generic, generic_url, loopback,
                                          ollama_model, ollama_names, opencode, opencode_url, openrouter,
                                          openrouter_url)
from devbox.secrets import key_ref, secrets_config
from devbox.store import providers

TTL = 600  # seconds a fetched list is served from the cache
BILLING = ('per_token', 'subscription', 'none')

_cache = {}  # fingerprint -> (fetched at, result)
_inflight = {}  # fingerprint -> task fetching it


class Target:
    """A remote environment whose helper reads a list on its own localhost. IDENTITY is the host or cluster the
    list belongs to; ASK is an async (request, timeout) that runs `provider-models` on it."""

    def __init__(self, environment, identity, ask):
        self.environment, self.ask = environment, ask
        self.key = (environment, json.dumps(identity, sort_keys=True))


def _now():
    return time.monotonic()


async def list_models(ident, timeout=TIMEOUT, login_remote=None, target=None):
    """{models, billing, source, free_text, error?} for provider IDENT, from the cache when it is fresh.
    A failure is not cached, so the next call (the form's Retry) asks again. A KeyError for an unknown id.
    LOGIN_REMOTE names the environment the OpenBao or Vault login lives in, when it isn't the gateway. With a
    TARGET, its helper reads the list and it is cached for that target alone."""
    config = providers.load().get(ident)
    if config is None:
        raise KeyError('Unknown provider %s' % ident)
    key = _fingerprint(ident, config, target)
    hit = _fresh_hit(ident, config, target)
    if hit:
        return hit[1]
    task = _inflight.get(key)
    if task is None:
        task = asyncio.ensure_future(_fetch(config, timeout, login_remote, target))
        _inflight[key] = task
        task.add_done_callback(lambda _t: _inflight.pop(key, None))
    result = await asyncio.shield(task)
    if 'error' not in result:
        _cache[key] = (_now(), result)
    return result


def cached(ident, config, model, target=None):
    """The cached entry for MODEL on provider IDENT (its Settings entry CONFIG) with the provider's billing, or
    None. Never fetches: the status hub calls it from its worker thread."""
    hit = _fresh_hit(ident, config, target)
    entry = next((m for m in hit[1]['models'] if m['id'] == model), None) if hit else None
    return {**entry, 'billing': hit[1]['billing']} if entry else None


def fresh(ident, config, target=None):
    """Whether IDENT (Settings entry CONFIG) has a list in the cache that is still fresh."""
    return _fresh_hit(ident, config, target) is not None


def _fresh_hit(ident, config, target):
    hit = _cache.get(_fingerprint(ident, config, target)) if config else None
    return hit if hit and _now() - hit[0] < TTL else None


async def context_of(ident, model, timeout, login_remote=None, target=None):
    """MODEL's context on provider IDENT in tokens, or None when the list doesn't give one in TIMEOUT seconds."""
    try:
        result = await asyncio.wait_for(list_models(ident, timeout, login_remote, target), timeout)
    except (asyncio.TimeoutError, KeyError):
        return None
    return next((m['context'] for m in result['models'] if m['id'] == model), None)


def for_agent(result, agent):
    """RESULT with only the models AGENT can run: Codex speaks Responses, Claude Code everything else."""
    keep = (lambda m: m['protocol'] == 'responses') if agent == 'codex' else (lambda m: m['protocol'] != 'responses')
    return {**result, 'models': [m for m in result['models'] if keep(m)]}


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


def _fingerprint(ident, config, target):
    return (ident, config.get('anthropic_url'), config.get('responses_url'), config.get('models'), config.get('key'),
            target.key if target else None)


async def _fetch(config, timeout, login_remote, target):
    source = config.get('models') or ''
    if source not in FETCHERS:
        return free_text(config, 'This provider has no model list')
    try:
        read = (_fetch_on_target(target, config, timeout, login_remote) if target
                else _fetch_here(config, timeout, login_remote))
        models = await asyncio.wait_for(read, timeout)
    # RuntimeError: the target is offline, or its helper is too old.
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError, RuntimeError) as exc:
        return {**free_text(config, ''), 'error': 'Could not read the model list: %s' % (_reason(exc))}
    models = sorted(models, key=lambda m: m['id'])
    return {'models': models, 'billing': billing(config), 'source': source, 'free_text': not models}


async def _fetch_here(config, timeout, login_remote):
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as http:
        return await FETCHERS[config['models']](http, config, login_remote)


async def _fetch_on_target(target, config, timeout, login_remote):
    """The list as TARGET's helper reads it. The key goes there only when the list turns out to want it."""
    request = {'source': config['models'], 'base_url': base_url(config)}
    reply = await target.ask(request, timeout)
    if 'needs_key' in reply:
        status = reply['needs_key']
        if config.get('key') in (None, '', 'none'):
            raise ValueError('HTTP %d' % status)
        key = await _key_for_target(config['key'], target.environment, login_remote, status)
        reply = await target.ask({**request, **key}, timeout)
    if not isinstance(reply.get('models'), list):
        raise ValueError('the helper sent no model list')
    return reply['models']


async def _key_for_target(ref, environment, login_remote, status):
    """What a `provider-models` request carries for the key: the reference, when it is a bao: one whose login
    lives on that environment, else the key itself, as a spawn there sends it."""
    if ref.startswith('bao:') and login_remote == environment:
        return {'key_ref': ref, 'bao': {'addr': secrets_config.addr(), 'namespace': secrets_config.namespace(),
                                        'label': secrets_config.label()}}
    return {'key': await _key(ref, login_remote, status)}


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


async def _fetch_openrouter(http, config, _login_remote):
    return openrouter(await _get_json(http, openrouter_url(base_url(config))))


async def _fetch_opencode(http, config, _login_remote):
    return opencode(await _get_json(http, opencode_url(base_url(config))))


async def _fetch_ollama(http, config, _login_remote):
    base = base_url(config)
    names = ollama_names(await _get_json(http, base + '/api/tags'))
    gate = asyncio.Semaphore(OLLAMA_SHOWS)

    async def show(name):
        async with gate:
            return ollama_model(name, await _get_json(http, base + '/api/show', json={'model': name}))

    return [m for m in await asyncio.gather(*(show(n) for n in names)) if m]


async def _fetch_generic(http, config, login_remote):
    url = generic_url(base_url(config))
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
