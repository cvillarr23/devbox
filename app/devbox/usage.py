"""Token usage of an agent session, read from its transcript: Claude's ~/.claude/projects/<slug>/<id>.jsonl or
Codex's rollout, ~/.codex/sessions/<date>/rollout-<time>-<thread id>.jsonl.

Either file only grows, so each call parses the bytes added since the last one and keeps
running totals per file. Runs where the agent runs: the gateway for local sessions, the
helper for remote ones.
"""
import glob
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

_cache = {}  # path -> the state of its reader (_state or _codex_state), with inode and offset
_rollouts = {}  # thread id -> rollout path, once found
_THREAD_ID = re.compile(r'[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}')


def _num(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _state():
    return {'seen': set(),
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


def priced(summary, pricing, pricing_of=None):
    """SUMMARY (summarize, context_level) of a session on a model provider, priced by PRICING: the provider's entry
    for the model ({context, price_in, price_out, price_read, billing}, prices in USD per million tokens) or None.

    The window is the model's context instead of the Claude guess, and None when the list gives none. Costs are
    only for a per-token provider with prices; a subscription, Ollama or a generic URL shows tokens. PRICES never
    applies here: a provider's model id can name a Claude model ("anthropic/claude-sonnet-4") at another price.

    Each of `models` gets the `price` and `cost` of its own entry, PRICING_OF(model); without PRICING_OF, of PRICING."""
    pricing = pricing or {}
    window = pricing.get('context')
    price = _per_token_price(pricing)
    context = summary['context']
    out = {**summary, 'window': window, 'billing': pricing.get('billing') or 'none',
           'pct': int(context * 100 / window) if window else None, 'cost': None, 'turn_cost': None, 'cold_cost': None}
    if price:
        out['cost'] = round(_spend(summary['totals'], price), 4)
        out['turn_cost'] = round(context * price['read'] / 1_000_000, 4)
        out['cold_cost'] = round(context * price['write_1h'] / 1_000_000, 4)
    if 'models' in summary:  # a helper older than per-model totals sends none, and its totals count as they are
        pricing_of = pricing_of or (lambda model: pricing)
        out['models'] = {m: _priced_model(entry, _per_token_price(pricing_of(m) or {}))
                         for m, entry in summary['models'].items()}
    return out


def _priced_model(entry, price):
    return {**entry, 'price': price, 'cost': round(_spend(entry['totals'], price), 4) if price else None}


def _spend(tokens, price):
    return sum(tokens.get(field, 0) * price[field] for field in price) / 1_000_000


def _per_token_price(pricing):
    return _provider_price(pricing) if pricing.get('billing') == 'per_token' else None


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
    state = _read_new(path, keep, _state, _add)
    if state is None:
        return None
    last = state['last']
    if not last:
        return None
    return {'context': last['context'], 'ttl': last['ttl'], 'last_at': last['at'], 'model': last['model'],
            'totals': dict(state['totals']), 'cost': _cost(state['models']), 'models': _model_usage(state['models']),
            'estimate': True}


def _read_new(path, keep, new_state, add):
    """The running state of the file at PATH after giving ADD each entry written since the last call, or None for a
    file that can't be read. A new or shrunk file starts over from NEW_STATE(). With KEEP False nothing is cached."""
    try:
        with open(path, 'rb') as f:
            info = os.fstat(f.fileno())
            state = _cache.get(path) if keep else None
            if state is None or state['inode'] != info.st_ino or info.st_size < state['offset']:
                state = {**new_state(), 'inode': info.st_ino, 'offset': 0}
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
            add(state, entry)
    state['offset'] += end
    return state


def summarize_codex(path):
    """What summarize returns, for the Codex rollout at PATH, or None before its first token count. Also `agent`
    ('codex') and `window`, the context window Codex reports (None when it doesn't). Codex records no cache
    lifetime, and a plan has no price per token, so `ttl` and every cost are None."""
    state = _read_new(path, True, _codex_state, _add_codex)
    if not state or not state['last']:
        return None
    last = state['last']
    totals = _codex_totals(state['total'])
    return {'agent': 'codex', 'context': last['context'], 'window': last['window'], 'ttl': None,
            'last_at': last['at'], 'model': state['model'], 'totals': totals, 'cost': None,
            'models': {m: {'totals': dict(t), 'cost': None} for m, t in state['models'].items() if any(t.values())},
            'estimate': True}


def summarize_pi(path):
    """What summarize returns, for the Pi session at PATH, or None before its first token count. Pi records
    its own per-turn cost and cache reads; a model without recorded cost falls back to the list price."""
    state = _read_new(path, True, _pi_state, _add_pi)
    if not state or not state['last']:
        return None
    last = state['last']
    models = {}
    for model, tokens in state['totals_by_model'].items():
        if not any(tokens.values()):
            continue
        recorded = state['cost_by_model'].get(model)
        models[model] = {'totals': dict(tokens),
                         'cost': round(recorded, 6) if recorded is not None else _cost({model: tokens})}
    costs = [entry['cost'] for entry in models.values()]
    cost = round(sum(costs), 4) if costs and all(c is not None for c in costs) else None
    return {'agent': 'pi', 'context': last['context'], 'window': None, 'ttl': None, 'last_at': last['at'],
            'model': last['model'], 'totals': dict(state['totals']), 'cost': cost, 'models': models,
            'billing': 'per_token', 'estimate': False}


def _pi_state():
    return {'totals': {k: 0 for k in ('input', 'output', 'read', 'write_5m', 'write_1h')},
            'totals_by_model': {}, 'cost_by_model': {}, 'last': None}


def _add_pi(state, entry):
    message = entry.get('message') if isinstance(entry, dict) else None
    usage = message.get('usage') if isinstance(message, dict) else None
    if entry.get('type') != 'message' or message.get('role') != 'assistant' or not isinstance(usage, dict):
        return
    provider = str(message.get('provider') or '')
    model = str(message.get('model') or '')
    model = '%s/%s' % (provider, model) if provider and model else model
    write = _num(usage.get('cacheWrite'))
    w1 = _num(usage.get('cacheWrite1h'))
    delta = {'input': _num(usage.get('input')), 'output': _num(usage.get('output')),
             'read': _num(usage.get('cacheRead')), 'write_5m': max(0, write - w1), 'write_1h': w1}
    per_model = state['totals_by_model'].setdefault(model, dict.fromkeys(state['totals'], 0))
    for field, tokens in delta.items():
        state['totals'][field] += tokens
        per_model[field] += tokens
    recorded = usage.get('cost')
    value = recorded.get('total') if isinstance(recorded, dict) else recorded
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        state['cost_by_model'][model] = state['cost_by_model'].get(model, 0) + value
    prompt = delta['input'] + delta['read'] + delta['write_5m'] + delta['write_1h']
    state['last'] = {'context': prompt, 'at': entry.get('timestamp'), 'model': model}


def _codex_state():
    return {'model': '', 'info': None, 'total': {}, 'models': {}, 'last': None}


def _add_codex(state, entry):
    payload = entry.get('payload')
    if not isinstance(payload, dict):
        return
    if entry.get('type') == 'turn_context':
        state['model'] = str(payload.get('model') or '')
    elif payload.get('type') == 'token_count':
        _add_token_count(state, payload.get('info'), entry.get('timestamp'))


def _add_token_count(state, info, at):
    """Codex repeats a count unchanged (on resume, or for new rate limits), which is not a new turn."""
    if not isinstance(info, dict) or info == state['info']:
        return
    total, last = info.get('total_token_usage'), info.get('last_token_usage')
    if not (isinstance(total, dict) and isinstance(last, dict)):
        return
    _add_model_spend(state, _codex_totals(state['total']), _codex_totals(total))
    window = _num(info.get('model_context_window'))
    # After a compaction only total_tokens is set: Codex's estimate of the context it kept.
    context = _num(last.get('input_tokens')) or _num(last.get('total_tokens'))
    state.update(info=info, total=total, last={'context': context, 'window': window or None, 'at': at})


def _add_model_spend(state, before, after):
    """Count what the totals gained for the model of the current turn."""
    spent = state['models'].setdefault(state['model'], dict.fromkeys(after, 0))
    for field, tokens in after.items():
        spent[field] += max(0, tokens - before[field])


def _codex_totals(use):
    """Codex's cumulative usage in the fields of a Claude summary. Its input_tokens includes what was read from
    and written to the cache."""
    read, write = _num(use.get('cached_input_tokens')), _num(use.get('cache_write_input_tokens'))
    return {'input': max(0, _num(use.get('input_tokens')) - read - write), 'output': _num(use.get('output_tokens')),
            'read': read, 'write_5m': write, 'write_1h': 0}


def rollout_path(agent):
    """The rollout of the Codex pane record AGENT: the path its hook reported, else the file named after its
    thread, since what the Codex daemon reports carries no path."""
    path = agent.get('transcript_path')
    if isinstance(path, str) and os.path.isabs(path):
        return path
    thread = agent.get('session_id')
    if not (isinstance(thread, str) and _THREAD_ID.fullmatch(thread)):
        return None
    if thread not in _rollouts:
        home = os.environ.get('CODEX_HOME') or os.path.expanduser('~/.codex')
        found = glob.glob(os.path.join(glob.escape(home), 'sessions/*/*/*/rollout-*-%s.jsonl' % thread))
        if not found:
            return None
        _rollouts[thread] = found[0]
    return _rollouts[thread]


def transcript_path(agent, home=None):
    """The transcript of the pane record AGENT: the path its harness reported, else the default one."""
    path = agent.get('transcript_path')
    if isinstance(path, str) and os.path.isabs(path):
        return path
    if agent.get('agent') == 'pi':
        return _pi_transcript(agent, home)
    session_id, cwd = agent.get('session_id'), agent.get('cwd')
    if not (session_id and isinstance(cwd, str) and cwd):
        return None
    slug = re.sub(r'[^A-Za-z0-9]', '-', cwd)
    return os.path.join(home or os.path.expanduser('~'), '.claude/projects', slug, session_id + '.jsonl')


_PI_SESSION_ID = re.compile(r'^[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?$')


def _pi_transcript(agent, home=None):
    """Find a Pi session file by its id when the extension did not report the path."""
    session_id = agent.get('session_id')
    if not isinstance(session_id, str) or not _PI_SESSION_ID.fullmatch(session_id):
        return None
    env = os.environ
    agent_dir = env.get('PI_CODING_AGENT_DIR') or os.path.join(home or os.path.expanduser('~'), '.pi', 'agent')
    root = env.get('PI_CODING_AGENT_SESSION_DIR') or os.path.join(agent_dir, 'sessions')
    matches = sorted(glob.glob(os.path.join(glob.escape(root), '**', '*' + glob.escape(session_id) + '*.jsonl'),
                               recursive=True))
    return matches[-1] if matches else None


def for_status(status, warn=CONTEXT_WARN, high=CONTEXT_HIGH, window=None, hints=()):
    """The usage summary of the newest Claude agent in a session status, else of its newest Codex agent, or None,
    with the context level for WARN and HIGH (WINDOW and HINTS as in context_level)."""
    agent = _summarized_agent(status.get('agents', []))
    if not agent:
        return None
    summary = _summary_of(agent)
    return levelled(summary, warn, high, window, hints) if summary else None


def _summarized_agent(agents):
    """Claude comes first: a Codex it runs as a tool must not take over its session's chip."""
    for kind in ('claude', 'codex', 'pi'):
        found = [a for a in agents if a.get('agent') == kind]
        if found:
            return max(found, key=lambda a: a.get('updated_at') or 0)
    return None


def _summary_of(agent):
    if agent['agent'] == 'pi':
        path = transcript_path(agent)
        return summarize_pi(path) if path else None
    if agent['agent'] == 'codex':
        path = rollout_path(agent)
        return summarize_codex(path) if path else None
    path = transcript_path(agent)
    return summarize(path) if path else None


def levelled(summary, warn, high, window=None, hints=()):
    """SUMMARY with its context level (see context_level)."""
    if summary.get('agent') == 'codex':
        return _codex_levelled(summary, warn, high)
    return {**summary, **context_level(summary['context'], str(summary.get('model') or ''), warn, high, window, hints)}


def _codex_levelled(summary, warn, high):
    """Codex reports its own window, so the Claude guess and the context_window setting don't apply."""
    window = summary.get('window')
    level = context_level(summary['context'], '', warn, high, window)
    return {**summary, **level, 'pct': level['pct'] if window else None}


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
        if isinstance(entry, dict):
            found = _turn_context(entry)
            if found:
                return found
    return None


def _turn_context(entry):
    """{context, model} from ENTRY when it is a Claude or Pi assistant turn with usage, else None."""
    state = _state()
    _add(state, entry)
    if state['last']:
        return {'context': state['last']['context'], 'model': state['last']['model']}
    pi_state = _pi_state()
    _add_pi(pi_state, entry)
    if pi_state['last']:
        return {'context': pi_state['last']['context'], 'model': pi_state['last']['model']}
    return None
