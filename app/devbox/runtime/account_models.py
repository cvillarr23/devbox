"""Which models a provider's account can use, read by the gateway with the provider's saved key.

OpenRouter's public list has models that an account's own settings exclude, and every request to one fails, so
`--model auto` only picks from the ids listed here. The answer is cached for ten minutes per provider. The key is read
as a spawn reads it, goes only to the provider's own origin, and is never cached, logged or returned. A bao: key whose
login lives on a remote environment is read, and the request made, by that environment's helper (a
provider_spend.Helper). Gateway only; model_sources holds what the helper shares. See docs/reference/providers.md.
"""
import asyncio
import time

import aiohttp

from devbox.runtime import provider_spend, spawn
from devbox.runtime.model_sources import TIMEOUT, account_ids, account_url, base_url

TTL = 600  # seconds an answer is served from the cache

_cache = {}  # fingerprint -> (read at, ids)
_inflight = {}  # fingerprint -> task reading it


def _now():
    return time.monotonic()


async def usable(ident, config, helper=None):
    """{ids} for provider IDENT with Settings entry CONFIG, or {error} saying why they can't be read. A failure is not
    cached, and calls made together share one request."""
    key = (ident, base_url(config), config.get('key'), helper.environment if helper else None)
    hit = _cache.get(key)
    if hit and _now() - hit[0] < TTL:
        return {'ids': hit[1]}
    task = _inflight.get(key)
    if task is None:
        task = asyncio.ensure_future(_read(key, config, helper))
        _inflight[key] = task
        task.add_done_callback(lambda _t: _inflight.pop(key, None))
    return await asyncio.shield(task)


async def _read(key, config, helper):
    try:
        ids = await asyncio.wait_for(_ask_helper(config, helper) if helper else _ask_provider(config), TIMEOUT)
    except asyncio.TimeoutError:
        return {'error': 'timed out'}
    # RuntimeError: a key that can't be read, a target that is offline or a helper that is too old.
    except (aiohttp.ClientError, OSError, ValueError, RuntimeError) as exc:
        return {'error': str(exc) or type(exc).__name__}
    _cache[key] = (_now(), ids)
    return {'ids': ids}


async def _ask_helper(config, helper):
    reply = await helper.ask({'base_url': base_url(config), 'key_ref': config['key']}, TIMEOUT)
    if not isinstance(reply.get('ids'), list):
        raise ValueError('the helper sent no model ids')
    return reply['ids']


async def _ask_provider(config):
    if config.get('key') in (None, '', 'none'):
        raise ValueError('the provider has no key to ask with')
    key = await asyncio.to_thread(spawn.provider_key, {'key_ref': config['key']})
    return account_ids(await provider_spend.get_with_key(account_url(base_url(config)), key))
