"""Which model `--model auto` starts a session on: a low-cost one from the provider's own model list.

Pure: it takes the list provider_models read and the provider's Settings entry, so a changed limit counts for
the next pick with no restart. The score is one public benchmark, Artificial Analysis's coding-agent index as
OpenRouter lists it. Gateway only. See docs/reference/providers.md.
"""
import time

from devbox.store import providers

# The estimated cost of a ticket: what a typical small one takes, in millions of tokens. Most of the input is the
# conversation read again from the cache.
NEW_INPUT, CACHED_INPUT, OUTPUT = 0.5, 4.5, 0.04
DEFAULTS = {'max_cost': 0.5, 'min_score': 45, 'min_gain': 3, 'never': [], 'claude': False}
EXPIRY_MARGIN = 7 * 86400  # seconds before its last day a model is no longer picked
SCORE_SOURCE = "Artificial Analysis's coding-agent index, as OpenRouter lists it"


def choose(listed, config, account):
    """{pick, candidates, limits, score_source, reason?} for a provider with Settings entry CONFIG, model list
    LISTED (provider_models.list_models) and the models its ACCOUNT can use (account_models.usable). The candidates
    are the models within the limits that the account can use, cheapest first; `worth`
    marks the ones that score clearly higher than every cheaper one marked, and the dearest of those is the pick.
    Without a pick, `reason` says why."""
    limits = limits_of(config)
    fits = _candidates(listed['models'], limits) if providers.can_choose(config) else []
    candidates = [c for c in fits if c['id'] in account.get('ids', ())]
    worth = _worth_paying_for(candidates, limits['min_gain'])
    pick = worth[-1]['id'] if worth else None
    marked = [{**c, 'worth': c in worth, 'pick': c['id'] == pick} for c in candidates]
    answer = {'pick': pick, 'candidates': marked, 'limits': limits, 'score_source': SCORE_SOURCE}
    return answer if pick else {**answer, 'reason': _why_none(listed, config, account, limits, fits)}


def limits_of(config):
    """The provider's own limits over the defaults."""
    return {name: config.get('auto_' + name, default) for name, default in DEFAULTS.items()}


def ticket_cost(entry):
    """USD for a typical small ticket. Without a cache price, cached input pays the full one."""
    cached = entry['price_in'] if entry['price_read'] is None else entry['price_read']
    return NEW_INPUT * entry['price_in'] + CACHED_INPUT * cached + OUTPUT * entry['price_out']


def _candidates(models, limits):
    fits = [{'id': m['id'], 'cost': round(ticket_cost(m), 4), 'score': m['score'], 'context': m['context']}
            for m in models if _is_rated(m) and _is_plain_paid_model(m) and _is_allowed(m['id'], limits)
            and not _expires_soon(m) and _within_limits(m, limits)]
    return sorted(fits, key=lambda c: (c['cost'], -c['score'], c['id']))


def _is_rated(entry):
    """Whether it has a score. An older helper's entries have no such field."""
    return entry.get('score') is not None


def _is_plain_paid_model(entry):
    """Not an alias that can change model (~), a :free, :batch or :tee variant, or a router, which has no price."""
    return (not entry['id'].startswith('~') and ':' not in entry['id']
            and bool(entry['price_in']) and entry['price_out'] is not None)


def _is_allowed(ident, limits):
    return ident not in limits['never'] and (limits['claude'] or not _is_claude(ident))


def _is_claude(ident):
    return ident.startswith('anthropic/') or 'claude' in ident


def _expires_soon(entry):
    last_day = time.strftime('%Y-%m-%d', time.gmtime(time.time() + EXPIRY_MARGIN))
    return bool(entry.get('expires')) and entry['expires'] <= last_day


def _within_limits(entry, limits):
    return entry['score'] >= limits['min_score'] and ticket_cost(entry) <= limits['max_cost']


def _worth_paying_for(candidates, min_gain):
    """Of CANDIDATES, cheapest first, the ones that score clearly higher than the last one kept."""
    kept = []
    for candidate in candidates:
        if not kept or (candidate['score'] > kept[-1]['score'] and candidate['score'] >= kept[-1]['score'] + min_gain):
            kept.append(candidate)
    return kept


def _why_none(listed, config, account, limits, fits):
    if not providers.can_choose(config):
        return 'its model list has no prices and scores to pick from'
    if listed.get('error'):
        return listed['error']
    if not any(_is_rated(m) for m in listed['models']):
        return 'its model list has no benchmark scores'
    if fits and account.get('error'):
        return 'could not read which models its account can use: %s' % account['error']
    if fits:
        return "its account can't use any model within the limits; check the account's settings at the provider"
    return ('no model costs at most $%g a ticket and scores at least %g; change the limits in Settings, Providers'
            % (limits['max_cost'], limits['min_score']))
