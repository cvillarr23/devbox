"""Token usage of a Claude session, read from its transcript (~/.claude/projects/<slug>/<id>.jsonl).

The transcript only grows, so each call parses the bytes added since the last one and keeps
running totals per file. Runs where the agent runs: the gateway for local sessions, the
helper for remote ones.
"""
import json
import os
import re

# API-equivalent list prices in USD per million tokens, by model family (see `family`). An estimate:
# plans, discounts and price changes are not reflected, and a model not listed has no cost.
# Source: the pricing page on platform.claude.com, checked 2026-12-25. Cache writes are 1.25x the input
# price for the 5-minute TTL and 2x for the 1-hour TTL; each model has its own cache read price.
WRITE_5M, WRITE_1H = 1.25, 2.0


def _price(inp, out, read):
    return {'input': inp, 'output': out, 'read': read, 'write_5m': inp * WRITE_5M, 'write_1h': inp * WRITE_1H}


PRICES = (
    ('opus-5-6', _price(4.0, 20.0, 0.20)),
    ('opus-5-5', _price(4.0, 20.0, 0.20)),
    ('opus-5', _price(5.0, 25.0, 0.50)),
    ('opus-4', _price(5.0, 25.0, 0.50)),  # Opus 4.5 to 4.8
    ('sonnet-5-6', _price(2.0, 10.0, 0.10)),
    ('sonnet-5-5', _price(2.0, 10.0, 0.10)),
    ('sonnet-5', _price(2.0, 10.0, 0.20)),
    ('sonnet-4', _price(3.0, 15.0, 0.30)),  # Sonnet 4, 4.5 and 4.6
    ('fable-5-2', _price(8.0, 40.0, 0.20)),
    ('fable-5-1', _price(10.0, 50.0, 0.25)),
    ('fable-5', _price(10.0, 50.0, 1.00)),
    ('haiku-5-5', _price(0.10, 0.50, 0.01)),
    ('haiku-4-5', _price(1.0, 5.0, 0.10)),
)
# A request whose prompt (input, cache reads and cache writes) is over LONG_PROMPT tokens is priced here in full.
LONG_PROMPT = 100_000
LONG_PRICES = {'haiku-5-5': _price(0.50, 2.50, 0.05)}
# Versions that share a PRICES entry. Opus 4.0 cost more than the later 4.x, so it has no entry of its own.
SHARED = {'opus-4': None, 'opus-4-5': 'opus-4', 'opus-4-6': 'opus-4', 'opus-4-7': 'opus-4', 'opus-4-8': 'opus-4',
          'sonnet-4-5': 'sonnet-4', 'sonnet-4-6': 'sonnet-4'}
LINES = ('opus', 'sonnet', 'haiku', 'fable', 'mythos')
FAMILIES = tuple(key for key, _ in PRICES) + LINES + ('claude',)  # what `family` returns, besides 'other'
MIXED_ALIASES = ('best', 'opusplan')  # Claude Code aliases that name no single line
# A line and up to two version numbers of one or two digits, so a date after them is not a version.
_MODEL = re.compile(r'(?<![a-z])(%s)(?![a-z])(?:[-.]?(\d{1,2})(?!\d)(?:[-.](\d{1,2})(?!\d))?)?' % '|'.join(LINES))
TTL_5M, TTL_1H = 300, 3600
# Context window in tokens. A transcript's model id carries no window, but the launch model does
# for the extended one ("claude-opus-4-7[1m]"), so any model id naming it counts. The models that run
# with it by default are matched by a substring of the id, like PRICES. Otherwise the standard window
# is assumed, and a context already past it proves the extended one.
WINDOW, WINDOW_EXTENDED = 200_000, 1_000_000
EXTENDED_BY_DEFAULT = ('opus-5', 'sonnet-5', 'fable-5')
# Where a session's context turns costly, in tokens: every turn resends the whole history, so cost
# follows the absolute size and not the share of the window.
CONTEXT_WARN, CONTEXT_HIGH = 150_000, 250_000
# The range Claude Code accepts for its auto-compact window, in tokens.
AUTOCOMPACT_MIN, AUTOCOMPACT_MAX = 100_000, 1_000_000
TAIL_BYTES = (256 * 1024, 4 * 1024 * 1024)  # how much of a transcript's end last_context reads, then retries with

_cache = {}  # path -> {inode, offset, seen, totals, last}


def _num(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _state():
    return {'inode': None, 'offset': 0, 'seen': set(),
            'totals': {'input': 0, 'output': 0, 'read': 0, 'write_5m': 0, 'write_1h': 0},
            'models': {}, 'last': None}


def _add(state, entry):
    message = entry.get('message')
    usage = message.get('usage') if isinstance(message, dict) else None
    if entry.get('type') != 'assistant' or not isinstance(usage, dict):
        return
    model = message.get('model') or ''
    if model.startswith('<'):  # synthetic entries (<synthetic>) carry no real usage
        return
    key = (message.get('id'), entry.get('requestId'))
    if key[0] and key in state['seen']:
        return  # a streamed turn is written once per content block, with the same usage
    state['seen'].add(key)
    created = usage.get('cache_creation') if isinstance(usage.get('cache_creation'), dict) else {}
    w5, w1 = _num(created.get('ephemeral_5m_input_tokens')), _num(created.get('ephemeral_1h_input_tokens'))
    write = _num(usage.get('cache_creation_input_tokens'))
    if not (w5 or w1):  # no breakdown recorded: count it as the default 5m write
        w5 = write
    delta = {'input': _num(usage.get('input_tokens')), 'output': _num(usage.get('output_tokens')),
             'read': _num(usage.get('cache_read_input_tokens')), 'write_5m': w5, 'write_1h': w1}
    totals = state['totals']
    per_model = state['models'].setdefault(model, dict.fromkeys(totals, 0))
    for field, tokens in delta.items():
        totals[field] += tokens
        per_model[field] += tokens
    prompt = delta['input'] + delta['read'] + delta['write_5m'] + delta['write_1h']
    if _long_priced(model, prompt):
        _add_long(per_model, delta)
    state['last'] = {'context': prompt,
                     'at': entry.get('timestamp'), 'model': model,
                     'ttl': TTL_1H if w1 else TTL_5M if w5 else None}


def _long_priced(model, prompt):
    return prompt > LONG_PROMPT and family(model) in LONG_PRICES


def _add_long(per_model, delta):
    """Count a long request's tokens again as long_<field>: totals alone can't tell which requests were long. The
    plain fields keep every token, so a reader that doesn't know these still counts them all."""
    for field, tokens in delta.items():
        per_model['long_' + field] = per_model.get('long_' + field, 0) + tokens


def price_of(model, prompt=0):
    """The per-million prices of one request to MODEL with PROMPT tokens of input, or None for a model not listed."""
    if _long_priced(model, prompt):
        return LONG_PRICES[family(model)]
    return dict(PRICES).get(family(model))


def cost(models):
    """USD for {model: tokens}, unrounded; None when any tokens belong to a model without a price."""
    total = 0.0
    for model, tokens in models.items():
        price = price_of(model)
        if price is None:
            if any(tokens.values()):
                return None
            continue
        total += (sum(tokens.get(field, 0) * price[field] for field in price) + _long_extra(model, tokens, price)) / 1_000_000
    return total


def _long_extra(model, tokens, price):
    """What the long requests in TOKENS cost over PRICE, which already covers them once."""
    long = LONG_PRICES.get(family(model))
    return sum(tokens.get('long_' + field, 0) * (long[field] - price[field]) for field in price) if long else 0


def _cost(models):
    total = cost(models)
    return None if total is None else round(total, 4)


def _model_usage(models):
    """{model: {totals, cost}} for each model with any tokens; `cost` is None for a model without a price."""
    return {model: {'totals': dict(tokens), 'cost': _cost({model: tokens})}
            for model, tokens in models.items() if any(tokens.values())}


def family(model):
    """The model family of a model id, for counting: the PRICES key of a listed version (opus-5-5, sonnet-4, ...),
    the line of an alias or a version not listed (opus), claude for any other Claude model, or other. An alias
    never counts as a version: which one it means changes over time."""
    model = str(model or '').lower().replace('[1m]', '')
    found = _MODEL.search(model) if 'claude' in model else _MODEL.fullmatch(model)
    if not found:
        return 'claude' if 'claude' in model or model in MIXED_ALIASES else 'other'
    version = '-'.join(part for part in found.groups() if part)
    version = SHARED.get(version, version)
    return version if version in FAMILIES else found.group(1)


def parse_context_window(text):
    """The override for a context window: None for "auto" (or empty), else a token count of at least 10000."""
    text = str(text).strip().lower()
    if text in ('', 'auto'):
        return None
    if not text.isdigit() or int(text) < 10_000:
        raise ValueError('auto, or a number of tokens of at least 10000')
    return int(text)


def parse_autocompact(text):
    """The token count a session auto-compacts at: None for "off" (also "auto" or empty), else a count in
    Claude Code's range, plain or with a k or m suffix (250k, 250000, 1m)."""
    text = str(text).strip().lower()
    if text in ('', 'off', 'auto'):
        return None
    scale = {'k': 1000, 'm': 1_000_000}.get(text[-1], 1)
    digits = text[:-1] if scale > 1 else text
    count = int(digits) * scale if digits.isdigit() else 0
    if not AUTOCOMPACT_MIN <= count <= AUTOCOMPACT_MAX:
        raise ValueError('off, or a number of tokens from 100000 to 1000000, like 250k')
    return count


def window_of(context, models=(), override=None):
    """The context window in tokens: OVERRIDE when set, else the extended one when a model id in MODELS names
    it ([1m]) or is one that has it by default or CONTEXT is already past the standard one, else the standard one."""
    if override:
        return override
    if any(_extended(str(m).lower()) for m in models) or context > WINDOW:
        return WINDOW_EXTENDED
    return WINDOW


def _extended(model):
    return '[1m]' in model or any(key in model for key in EXTENDED_BY_DEFAULT)


def _turn_cost(context, model):
    """USD to read CONTEXT tokens from a warm cache: what each further turn costs at least. None for a model without a price."""
    price = price_of(model, context)
    return None if price is None else round(context * price['read'] / 1_000_000, 4)


def _cold_cost(context, model):
    """USD to write CONTEXT tokens to the cache again: what a wake after the cache expired costs, at the 1-hour write price. None for a model without a price."""
    price = price_of(model, context)
    return None if price is None else round(context * price['write_1h'] / 1_000_000, 4)


def context_level(context, model, warn, high, window=None, hints=()):
    """{level, pct, context, turn_cost, cold_cost} for a context of CONTEXT tokens; `level` is None below WARN tokens, 'warn' from
    WARN and 'high' from HIGH. A HIGH below WARN counts as WARN, so the levels never invert. `pct` is only
    for display: the share of the window.
    WINDOW is the configured override in tokens; HINTS are other model ids of the session (its launch model)."""
    pct = int(context * 100 / window_of(context, (model, *hints), window))
    level = 'high' if context >= max(high, warn) else 'warn' if context >= warn else None
    return {'level': level, 'pct': pct, 'context': context, 'turn_cost': _turn_cost(context, model),
            'cold_cost': _cold_cost(context, model)}


def priced(summary, pricing):
    """SUMMARY (summarize, context_level) of a session on a model provider, priced by PRICING: the provider's entry
    for the model ({context, price_in, price_out, price_read, billing}, prices in USD per million tokens) or None.

    The window is the model's context instead of the Claude guess, and None when the list gives none. Costs are
    only for a per-token provider with prices; a subscription, Ollama or a generic URL shows tokens. PRICES never
    applies here: a provider's model id can name a Claude model ("anthropic/claude-sonnet-4") at another price."""
    pricing = pricing or {}
    window = pricing.get('context')
    billing = pricing.get('billing') or 'none'
    price = _provider_price(pricing) if billing == 'per_token' else None
    context = summary['context']
    out = {**summary, 'window': window, 'billing': billing, 'pct': int(context * 100 / window) if window else None,
           'cost': None, 'turn_cost': None, 'cold_cost': None}
    out['models'] = {m: {**entry, 'cost': None} for m, entry in summary.get('models', {}).items()}
    if price:
        out['cost'] = round(sum(summary['totals'].get(f, 0) * price[f] for f in price) / 1_000_000, 4)
        out['turn_cost'] = round(context * price['read'] / 1_000_000, 4)
        out['cold_cost'] = round(context * price['write_1h'] / 1_000_000, 4)
        out['models'] = {m: {**entry, 'cost': round(sum(entry['totals'].get(f, 0) * price[f] for f in price) / 1_000_000, 4)}
                         for m, entry in summary.get('models', {}).items()}
    return out


def _provider_price(pricing):
    """PRICES' shape from a provider's prices: cache writes at the input price, reads at the cache price when
    the provider gives one. None without both input and output prices."""
    inp, out = pricing.get('price_in'), pricing.get('price_out')
    if inp is None or out is None:
        return None
    read = pricing.get('price_read')
    return {'input': inp, 'output': out, 'read': inp if read is None else read, 'write_5m': inp, 'write_1h': inp}


def summarize(path, keep=True):
    """{context, ttl, last_at, model, totals, cost, models, estimate} for the transcript at PATH, or None.

    `ttl` is the cache lifetime the last turn recorded (seconds), None when it recorded none.
    `last_at` is that turn's ISO timestamp; warmth is the caller's to work out from it.
    `models` is {model: {totals, cost}}: the same totals split by the model that spent them. A model in LONG_PRICES
    also has long_<field> totals, the part of each field that long requests spent.
    With KEEP False the running totals are not cached: for a transcript read once, like an ended session's."""
    try:
        with open(path, 'rb') as f:
            info = os.fstat(f.fileno())
            state = _cache.get(path) if keep else None
            if state is None or state['inode'] != info.st_ino or info.st_size < state['offset']:
                state = _state()
                state['inode'] = info.st_ino
                if keep:
                    _cache[path] = state
            f.seek(state['offset'])
            chunk = f.read()
    except OSError:
        return None
    end = chunk.rfind(b'\n') + 1  # a line still being written is read next time
    for line in chunk[:end].splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            _add(state, entry)
    state['offset'] += end
    last = state['last']
    if not last:
        return None
    return {'context': last['context'], 'ttl': last['ttl'], 'last_at': last['at'], 'model': last['model'],
            'totals': dict(state['totals']), 'cost': _cost(state['models']), 'models': _model_usage(state['models']),
            'estimate': True}


def transcript_path(agent, home=None):
    """The transcript of the Claude pane record AGENT: the path its hook reported, else the default one."""
    path = agent.get('transcript_path')
    if isinstance(path, str) and os.path.isabs(path):
        return path
    session_id, cwd = agent.get('session_id'), agent.get('cwd')
    if not (session_id and isinstance(cwd, str) and cwd):
        return None
    slug = re.sub(r'[^A-Za-z0-9]', '-', cwd)
    return os.path.join(home or os.path.expanduser('~'), '.claude/projects', slug, session_id + '.jsonl')


def for_status(status, warn=CONTEXT_WARN, high=CONTEXT_HIGH, window=None, hints=()):
    """The usage summary of the newest Claude agent in a session status, or None, with the context level for WARN and HIGH
    (WINDOW and HINTS as in context_level)."""
    agents = [a for a in status.get('agents', []) if a.get('agent') == 'claude']
    if not agents:
        return None
    agent = max(agents, key=lambda a: a.get('updated_at') or 0)
    path = transcript_path(agent)
    summary = summarize(path) if path else None
    if summary:
        summary.update(context_level(summary['context'], summary['model'], warn, high, window, hints))
    return summary


def last_context(path):
    """{context, model} of the last turn in the transcript at PATH, or None, reading only the end of the file.
    A hook runs in a fresh process on every prompt, so summarize()'s cache is empty there and it would parse
    megabytes in exactly the long sessions this is for."""
    try:
        with open(path, 'rb') as f:
            size = os.fstat(f.fileno()).st_size
            for tail in TAIL_BYTES:
                start = max(0, size - tail)
                f.seek(start)
                found = _last_turn(f.read(), start > 0)
                if found or start == 0:
                    return found
    except OSError:
        pass
    return None


def _last_turn(chunk, cut):
    lines = chunk.splitlines()
    if cut:
        lines = lines[1:]  # the first line starts before the chunk
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        state = _state()
        if isinstance(entry, dict):
            _add(state, entry)
        if state['last']:
            return {'context': state['last']['context'], 'model': state['last']['model']}
    return None
