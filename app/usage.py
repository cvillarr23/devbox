"""Token usage of a Claude session, read from its transcript (~/.claude/projects/<slug>/<id>.jsonl).

The transcript only grows, so each call parses the bytes added since the last one and keeps
running totals per file. Runs where the agent runs: the gateway for local sessions, the
helper for remote ones.
"""
import json
import os
import re

# API-equivalent list prices in USD per million tokens, matched by a substring of the model
# id. An estimate: plans, discounts and price changes are not reflected. Unknown model: no cost.
PRICES = (
    ('opus', {'input': 5.0, 'output': 25.0, 'read': 0.5, 'write_5m': 6.25, 'write_1h': 10.0}),
    ('sonnet', {'input': 3.0, 'output': 15.0, 'read': 0.3, 'write_5m': 3.75, 'write_1h': 6.0}),
    ('haiku', {'input': 1.0, 'output': 5.0, 'read': 0.1, 'write_5m': 1.25, 'write_1h': 2.0}),
)
TTL_5M, TTL_1H = 300, 3600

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
    state['last'] = {'context': delta['input'] + delta['read'] + delta['write_5m'] + delta['write_1h'],
                     'at': entry.get('timestamp'), 'model': model,
                     'ttl': TTL_1H if w1 else TTL_5M if w5 else None}


def _cost(models):
    total = 0.0
    for model, tokens in models.items():
        price = next((p for key, p in PRICES if key in model), None)
        if price is None:
            if any(tokens.values()):
                return None
            continue
        total += sum(tokens[field] * price[field] for field in price) / 1_000_000
    return round(total, 4)


def summarize(path):
    """{context, ttl, last_at, model, totals, cost, estimate} for the transcript at PATH, or None.

    `ttl` is the cache lifetime the last turn recorded (seconds), None when it recorded none.
    `last_at` is that turn's ISO timestamp; warmth is the caller's to work out from it."""
    try:
        with open(path, 'rb') as f:
            info = os.fstat(f.fileno())
            state = _cache.get(path)
            if state is None or state['inode'] != info.st_ino or info.st_size < state['offset']:
                state = _cache[path] = _state()
                state['inode'] = info.st_ino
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
            'totals': dict(state['totals']), 'cost': _cost(state['models']), 'estimate': True}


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


def for_status(status):
    """The usage summary of the newest Claude agent in a session status, or None."""
    agents = [a for a in status.get('agents', []) if a.get('agent') == 'claude']
    if not agents:
        return None
    agent = max(agents, key=lambda a: a.get('updated_at') or 0)
    path = transcript_path(agent)
    return summarize(path) if path else None
