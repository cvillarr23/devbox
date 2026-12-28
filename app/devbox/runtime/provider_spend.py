"""What a model provider's key has spent against the limit set in Settings, read by the gateway.

The provider counts the spend, so it covers everything its key was used for, not only devbox sessions. A reading is
cached for a minute per provider, and never used past the reset of the window it was read in. The limit is compared
outside the cache, so a raised one counts at once. The key is read as a spawn reads it, goes only to the provider's
own URL, and is never cached, logged or returned. A bao: key whose login lives on a remote environment is read, and
the request made, by that environment's helper (a Helper). Gateway only; spend_sources holds what the helper shares.
See docs/reference/providers.md.
"""
import asyncio
import json
import time

import aiohttp

from devbox.runtime import spawn, spend_sources
from devbox.runtime.model_sources import base_url

TTL = 60  # seconds a reading is served from the cache
TIMEOUT = spend_sources.TIMEOUT
WARN_AT = 0.8  # the share of the limit from which a spawn and the dashboard warn

_cache = {}  # fingerprint -> (when it was asked for, reading)
_inflight = {}  # fingerprint -> task reading it


class Helper:
    """The remote environment whose helper reads the spend; ASK is an async (request, timeout) that runs
    `provider-spend` there."""

    def __init__(self, environment, ask):
        self.environment, self.ask = environment, ask


def _now():
    return time.time()


def limited(config):
    """Whether the provider with Settings entry CONFIG has a spending limit."""
    return bool(config and config.get('limit_usd') and config.get('limit_period'))


async def status(ident, config, helper=None):
    """{limit, period, resets_at, level, spent, key_limit, error?} for provider IDENT with a limit in its Settings
    entry CONFIG. LEVEL is ok, warn or reached, or unknown when the spend can't be read, with ERROR saying why.
    RESETS_AT is in epoch seconds, amounts in USD."""
    try:
        reading = await _reading(ident, config, helper)
    # RuntimeError: a key that can't be read, a target that is offline or a helper that is too old.
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError, RuntimeError) as exc:
        return unreadable(config, _reason(exc))
    spent = reading['usage'][config['limit_period']]
    return {**_limit(config), 'level': _level(spent, config['limit_usd']), 'spent': spent, 'key_limit': reading['key_limit']}


def unreadable(config, reason):
    """The status of a limited provider whose spend can't be read, for REASON."""
    return {**_limit(config), 'level': 'unknown', 'spent': None, 'key_limit': None, 'error': reason}


def message(ident, config, spend):
    """What a spawn says about SPEND (a status) of provider IDENT: '' while there is nothing to say."""
    if not spend or spend['level'] == 'ok':
        return ''
    label, period = config.get('label') or ident, spend['period']
    if spend['level'] == 'unknown':
        return 'Could not check the %s spending limit of %s: %s' % (period, label, spend['error'])
    if spend['level'] == 'warn':
        return '%s is close to its %s spending limit: %s' % (label, period, _figures(spend))
    return (reached(ident, config, spend) + '. Raise the limit in Settings, Providers, or start on another provider or '
            'the Claude plan (provider "plan")')


def reached(ident, config, spend):
    """That provider IDENT has reached its limit, with the figures."""
    return '%s has reached its %s spending limit: %s' % (config.get('label') or ident, spend['period'], _figures(spend))


def _figures(spend):
    resets = time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(spend['resets_at']))
    return '$%.2f of $%.2f spent, resets %s' % (spend['spent'], spend['limit'], resets)


def _limit(config):
    period = config['limit_period']
    return {'limit': config['limit_usd'], 'period': period, 'resets_at': spend_sources.window(period, _now())[1]}


def _level(spent, limit):
    if spent >= limit:
        return 'reached'
    return 'warn' if spent / limit >= WARN_AT else 'ok'


async def _reading(ident, config, helper):
    """The provider's spend as spend_sources.parse gives it, from the cache when it is fresh. A failure is not
    cached, and calls made together share one request."""
    key = (ident, base_url(config), config.get('key'), helper.environment if helper else None)
    hit = _cache.get(key)
    if hit and _fresh(hit[0], config['limit_period']):
        return hit[1]
    task = _inflight.get(key)
    if task is None:
        task = asyncio.ensure_future(_read(key, config, helper))
        _inflight[key] = task
        task.add_done_callback(lambda _t: _inflight.pop(key, None))
    return await asyncio.shield(task)


def _fresh(asked, period):
    """Whether a reading asked for at ASKED still counts: under a minute old and from the current window."""
    now = _now()
    return 0 <= now - asked < TTL and asked >= spend_sources.window(period, now)[0]


async def _read(key, config, helper):
    asked = _now()
    reading = await asyncio.wait_for(_ask_helper(config, helper) if helper else _ask_provider(config), TIMEOUT)
    _cache[key] = (asked, reading)
    return reading


async def _ask_helper(config, helper):
    reply = await helper.ask({'base_url': base_url(config), 'key_ref': config['key']}, TIMEOUT)
    spend = reply.get('spend')
    if not _is_reading(spend):
        raise ValueError('the helper sent no spend')
    return {'usage': spend['usage'], 'key_limit': spend.get('key_limit')}


def _is_reading(spend):
    usage = spend.get('usage') if isinstance(spend, dict) else None
    return isinstance(usage, dict) and all(isinstance(usage.get(p), (int, float)) for p in spend_sources.PERIODS)


async def _ask_provider(config):
    if config.get('key') == 'none':
        raise ValueError('the provider has no key to ask with')
    key = await asyncio.to_thread(spawn.provider_key, {'key_ref': config.get('key') or ''})
    return spend_sources.parse(await _get_with_key(spend_sources.key_url(base_url(config)), key))


async def _get_with_key(url, key):
    """The JSON at URL asked with KEY, following no redirect. The errors are replaced, not passed on: aiohttp's carry
    the request's headers, and a header it can't encode is quoted in the message."""
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT)) as http:
            async with http.get(url, headers={'Authorization': 'Bearer ' + key}, allow_redirects=False) as response:
                status, text = response.status, await response.text()
    except (aiohttp.ClientError, ValueError) as exc:
        raise ValueError('could not read %s (%s)' % (url, type(exc).__name__)) from None
    if status != 200:
        raise ValueError("HTTP %d with the provider's key" % status)
    try:
        return json.loads(text)
    except ValueError:
        raise ValueError('the reply is not JSON') from None


def _reason(exc):
    if isinstance(exc, asyncio.TimeoutError):
        return 'timed out'
    return str(exc) or type(exc).__name__
