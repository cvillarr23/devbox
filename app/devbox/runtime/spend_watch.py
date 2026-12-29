"""Tells running sessions and their PMs once a provider's spending limit is reached. Nothing is stopped.

`cycle` reads the spend of each provider that has a limit and a live session. A session on it gets a quiet
message, since waking it would spend more; the PM of such sessions gets an urgent one, unless it runs on the same
provider. What a session was told is kept in its runtime.json entry with the window and the limit, so a restart
repeats nothing, and a new window or a changed limit that is reached tells it again. Gateway only.
"""
import asyncio

from devbox.messaging import message_router, messages
from devbox.runtime import provider_spend
from devbox.store import providers

CYCLE_TICKS = 300
BUDGET = 60  # seconds for one pass
TOLD = 'spend_told'  # the session entry's {provider id: mark}


async def cycle(rt):
    registry = providers.load()
    limited = {ident: names for ident, names in _sessions_by_provider(rt, registry).items()
               if provider_spend.limited(registry[ident])}
    await asyncio.gather(*(_check(rt, ident, registry[ident], names) for ident, names in limited.items()))


def _sessions_by_provider(rt, registry):
    """{provider id: [session]} of the live sessions that spend on the key their provider's Settings entry names."""
    found = {}
    for name, entry in rt.sessions.items():
        record = entry.get('provider') or {}
        if _same_account(record, registry.get(record.get('provider'))):
            found.setdefault(record['provider'], []).append(name)
    return found


def _same_account(record, config):
    """Whether the session still spends where CONFIG points: it keeps the URL and key it was spawned with."""
    return (bool(config) and record.get('base_url') == config.get('anthropic_url')
            and providers.same_key(record['provider'], record.get('key_ref'), config.get('key')))


async def _check(rt, ident, config, names):
    """Tell everyone concerned that provider IDENT, which the sessions NAMES run on, has reached its limit."""
    spend = await rt.provider_spend(ident, config, (rt.sessions.get(names[0]) or {}).get('environment'))
    if spend['level'] != 'reached':
        return
    mark = [spend['resets_at'], spend['period'], spend['limit']]
    reached = provider_spend.reached(ident, config, spend)
    for name, children in _recipients(rt, names).items():
        if not _told(rt, name, ident, mark):
            await _tell(rt, name, ident, mark, _body(reached, name in names, children), 'quiet' if name in names else 'urgent')


def _recipients(rt, names):
    """{session: its children among NAMES}: the sessions NAMES, and the nearest live ancestor of each."""
    found = {name: [] for name in names}
    for name in names:
        pm = rt._live_ancestor(name)
        if pm:
            found.setdefault(pm, []).append(name)
    return found


def _body(reached, on_it, children):
    parts = [reached + '. Nothing was stopped, and new sessions on it are refused until the reset or a higher limit.']
    if on_it:
        parts.append('This session runs on it, so each further turn adds to the spend.')
    if children:
        parts.append('Your sessions on it, which keep spending: %s.' % ', '.join(sorted(children)))
    return ' '.join(parts)


def _told(rt, name, ident, mark):
    entry = rt.sessions.get(name)
    return entry is None or (entry.get(TOLD) or {}).get(ident) == mark


async def _tell(rt, name, ident, mark, body, urgency):
    """Send BODY and note it on the session's entry; a send that fails is tried again on the next pass."""
    try:
        await message_router._route(rt, messages.DIGEST_SENDER, name, None, 'update', body, urgency)
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        print('Could not tell %s about the spending limit of %s: %s' % (name, ident, exc), flush=True)
        return
    entry = rt.sessions.get(name)
    if entry:
        entry[TOLD] = {**(entry.get(TOLD) or {}), ident: mark}
        rt.save()
