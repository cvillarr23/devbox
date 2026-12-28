"""What a provider's model list says, and where each source serves it: shared by the gateway
(provider_models, which fetches with aiohttp) and a remote target's helper (fetch, below), which reads a list on
the target's own localhost. Standard library only: it is part of the helper bundle and runs on Python 3.10.
"""
import concurrent.futures
import http.client
import ipaddress
import json
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

TIMEOUT = 10  # seconds one fetch may take in all, Ollama's per-model reads included
OLLAMA_SHOWS = 4  # Ollama /api/show reads at a time
MAX_REPLY = 5_000_000  # bytes of one reply a helper reads
# OpenCode's entries say what they are; only chat models run an agent.
OPENCODE_CHAT = 'chat'
# The statuses that mean a generic list wants a key.
NEEDS_KEY = (401, 403)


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


def base_url(config):
    return (config.get('anthropic_url') or config.get('responses_url') or '').rstrip('/')


def openrouter_url(base):
    parts = urlsplit(base)
    return '%s://%s/api/v1/models' % (parts.scheme, parts.netloc)


def account_url(base):
    """OpenRouter's list of the models the key's account can use."""
    return openrouter_url(base) + '/user'


def opencode_url(base):
    return (base[:-len('/anthropic')] if base.endswith('/anthropic') else base) + '/v1/models'


def generic_url(base):
    return base + '/v1/models'


# --- the helper's fetch -------------------------------------------------------------------------------

def fetch(source, base, key=None, timeout=TIMEOUT):
    """The `provider-models` helper operation: {models} read from BASE on this machine, {needs_key: status} when
    a generic list wants a key and none was given, or {error}. No error holds the key or a reply's text."""
    if not loopback({'anthropic_url': base}):
        return {'error': 'a helper reads a model list on localhost only'}
    if source not in READERS:
        return {'error': 'no model list of that kind'}
    deadline = time.monotonic() + timeout
    try:
        models = READERS[source](base, key if source == 'generic' else None, deadline)
    except urllib.error.HTTPError as exc:
        if source == 'generic' and key is None and exc.code in NEEDS_KEY:
            return {'needs_key': exc.code}
        return {'error': 'HTTP %d%s' % (exc.code, " with the provider's key" if key else '')}
    except (OSError, ValueError, http.client.HTTPException) as exc:
        # The type only: a header urllib can't encode is quoted in the message, key and all.
        return {'error': 'could not read %s (%s)' % (urlsplit(base).netloc, _kind(exc))}
    return {'models': models}


def fetch_account(base, key, timeout=TIMEOUT):
    """The `provider-account-models` helper operation: {ids} of the models KEY's account can use, or {error}. No error
    holds the key or a reply's text."""
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        return {'ids': account_ids(_get_json(account_url(base), time.monotonic() + timeout, key, opener=opener))}
    except urllib.error.HTTPError as exc:
        return {'error': "HTTP %d with the provider's key" % exc.code}
    except (OSError, ValueError, http.client.HTTPException) as exc:
        return {'error': 'could not read %s (%s)' % (urlsplit(base).netloc, _kind(exc))}


def _kind(exc):
    reason = getattr(exc, 'reason', None)
    return type(reason if isinstance(reason, BaseException) else exc).__name__


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib would carry the Authorization header to wherever a redirect points."""

    def redirect_request(self, *args):
        return None


def _get_json(url, deadline, key=None, body=None, opener=None):
    # No proxy by default: the target's http_proxy must not take a request for its own localhost.
    opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
    headers = {'Authorization': 'Bearer ' + key} if key else {}
    if body is not None:
        headers['Content-Type'] = 'application/json'
        body = json.dumps(body).encode()
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('timed out')
    with opener.open(urllib.request.Request(url, data=body, headers=headers), timeout=remaining) as response:
        data = response.read(MAX_REPLY + 1)
    if len(data) > MAX_REPLY:
        raise ValueError('the reply is too large')
    return json.loads(data)


def _read_openrouter(base, _key, deadline):
    return openrouter(_get_json(openrouter_url(base), deadline))


def _read_opencode(base, _key, deadline):
    return opencode(_get_json(opencode_url(base), deadline))


def _read_ollama(base, _key, deadline):
    names = ollama_names(_get_json(base + '/api/tags', deadline))

    def show(name):
        return ollama_model(name, _get_json(base + '/api/show', deadline, body={'model': name}))

    with concurrent.futures.ThreadPoolExecutor(OLLAMA_SHOWS) as pool:
        return [m for m in pool.map(show, names) if m]


def _read_generic(base, key, deadline):
    return generic(_get_json(generic_url(base), deadline, key))


READERS = {'openrouter': _read_openrouter, 'opencode': _read_opencode, 'ollama': _read_ollama,
           'generic': _read_generic}


# --- parsers: one per source, each from the reply's JSON to model entries ----------------------------

def _entry(ident, context=None, price_in=None, price_out=None, price_read=None, protocol='messages',
           score=None, expires=None):
    return {'id': ident, 'context': context, 'price_in': price_in, 'price_out': price_out, 'price_read': price_read,
            'protocol': protocol, 'score': score, 'expires': expires}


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
                            _per_million(pricing.get('input_cache_read'), 1e6),
                            score=_coding_score(m), expires=_date(m.get('expiration_date'))))
    return found


def account_ids(reply):
    """The ids in OpenRouter /api/v1/models/user."""
    return [m['id'] for m in _items(reply)]


def _coding_score(model):
    """Artificial Analysis's coding-agent index, as OpenRouter lists it, or None."""
    benchmarks = model.get('benchmarks') if isinstance(model.get('benchmarks'), dict) else {}
    analysis = benchmarks.get('artificial_analysis')
    score = analysis.get('coding_agent_index') if isinstance(analysis, dict) else None
    return score if isinstance(score, (int, float)) and not isinstance(score, bool) else None


def _date(value):
    """The YYYY-MM-DD a date or timestamp text starts with, or None."""
    return value[:10] if isinstance(value, str) and value else None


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
