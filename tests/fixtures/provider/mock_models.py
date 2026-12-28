"""Stand-in model lists: OpenRouter, OpenCode (pay-as-you-go and Go), Ollama and a generic /v1/models.

The replies keep the fields devbox reads from each source, trimmed from the live lists checked on
2026-12-25, plus entries each filter must drop (no tools, an embedding, a model OpenRouter serves only
through its batch API). `requests` logs every path asked for; `fail` makes every reply a 500. With `key` set,
a GET without it as a bearer token gets `refusal`; `bearers` logs the Authorization header of each request.
With `redirect` set, a GET is answered with a redirect there. OpenRouter's /api/v1/models/user, the models an
account can use, wants a bearer token and lists the whole public list, or only the ids in `account`. Like the
real one, its rows have no `benchmarks`.
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

OPENROUTER = {'data': [
    {'id': 'z-ai/glm-5.3', 'context_length': 1000000, 'supported_parameters': ['tools', 'temperature'],
     'pricing': {'prompt': '0.0000014', 'completion': '0.0000044', 'input_cache_read': '0.00000014'},
     'endpoints': ['/api/v1/chat/completions', '/api/v1/messages', '/api/v1/responses']},
    {'id': 'z-ai/glm-5.3:free', 'context_length': 1000000, 'supported_parameters': ['tools'],
     'pricing': {'prompt': '0', 'completion': '0'}, 'endpoints': ['/api/v1/messages']},
    {'id': 'acme/no-tools', 'context_length': 32000, 'supported_parameters': ['temperature'],
     'pricing': {'prompt': '0.000001', 'completion': '0.000001'}, 'endpoints': ['/api/v1/messages']},
    {'id': 'acme/batch-only', 'context_length': 32000, 'supported_parameters': ['tools'],
     'pricing': {'prompt': '0.000001', 'completion': '0.000001'}, 'endpoints': ['/api/v1/batches']},
]}


def rated(ident, score, price=(0.1, 0.4, 0.01), context=200000, **fields):
    """An OpenRouter entry with a coding-agent SCORE. PRICE is input, output and cache read in USD per million
    tokens; None for the last leaves it out."""
    pricing = {'prompt': str(price[0] / 1e6), 'completion': str(price[1] / 1e6)}
    if price[2] is not None:
        pricing['input_cache_read'] = str(price[2] / 1e6)
    return {'id': ident, 'context_length': context, 'supported_parameters': ['tools'], 'pricing': pricing,
            'endpoints': ['/api/v1/messages'], 'expiration_date': None,
            'benchmarks': {'artificial_analysis': {'coding_agent_index': score}}, **fields}


# What `--model auto` picks from: acme/better is the pick, and each of the last seven is left out by one filter.
OPENROUTER_RATED = {'data': [
    rated('acme/small', 46), rated('acme/same', 47, (0.12, 0.4, 0.012)), rated('acme/better', 52, (0.2, 0.8, 0.02)),
    rated('acme/no-tools', 60, supported_parameters=['temperature']), rated('acme/batch', 60, endpoints=['/api/v1/batches']),
    rated('acme/unrated', None), rated('~acme/latest', 60), rated('acme/better:free', 60, (0, 0, 0)),
    rated('acme/router', 60, (-1, -1, None)), rated('anthropic/claude-haiku-5.5', 60), *OPENROUTER['data']]}


def _opencode(ident, api, kind='chat', tools=True, context=1000000, price=(1.4, 4.4)):
    return {'id': ident, 'type': kind, 'capabilities': {'tools': {'supported': tools}}, 'limit': {'context': context},
            'cost': {'text': {'input': {'price': price[0], 'cache': {'read': 0.14}}, 'output': {'price': price[1]}}},
            'api': {api: {'base_url': 'https://example.invalid'}}, 'recommended_api': api}


OPENCODE = {'object': 'list', 'data': [
    _opencode('glm-5.3', 'messages'),
    _opencode('kimi-k3.1-pro', 'chat-completions', price=(2.0, 10.0)),
    _opencode('gpt-6-sol', 'responses', price=(2.0, 10.0)),
    _opencode('text-embedding-3-small', 'embeddings', kind='embedding', tools=False),
    _opencode('jev-1.14', 'systemone', kind='decision', tools=False),
]}
OPENCODE_GO = {'object': 'list', 'data': [_opencode('glm-5.3', 'messages'), _opencode('glm-5.3-flash', 'messages', price=(0.15, 0.5))]}
OLLAMA_TAGS = {'models': [{'name': 'qwen3-coder:30b'}, {'name': 'llava:7b'}]}
OLLAMA_SHOW = {
    'qwen3-coder:30b': {'capabilities': ['completion', 'tools'], 'model_info': {'general.architecture': 'qwen3moe', 'qwen3moe.context_length': 262144}},
    'llava:7b': {'capabilities': ['completion', 'vision'], 'model_info': {'llama.context_length': 4096}},
}
GENERIC = {'object': 'list', 'data': [{'id': 'local-model'}, {'id': 'other-model'}]}

# OpenRouter's GET /api/v1/key, the fields devbox reads
KEY = {'data': {'label': 'mock', 'usage': 40, 'usage_daily': 1.5, 'usage_weekly': 6, 'usage_monthly': 12.4,
                'limit': None, 'limit_reset': None, 'limit_remaining': None}}

ROUTES = {'/api/v1/key': KEY, '/api/v1/models': OPENROUTER, '/inference/v1/models': OPENCODE, '/inference/go/v1/models': OPENCODE_GO,
          '/api/tags': OLLAMA_TAGS, '/v1/models': GENERIC}


class MockModels:
    """The server on a free local port, run on a daemon thread."""

    def __init__(self):
        self.requests, self.fail = [], False
        self.key, self.refusal, self.bearers = None, 401, []
        self.redirect = self.account = None
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), _handler(self))
        self.url = 'http://127.0.0.1:%d' % self.server.server_address[1]

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


def _without_benchmarks(model):
    return {field: value for field, value in model.items() if field != 'benchmarks'}


def _handler(mock):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            mock.requests.append(self.path)
            mock.bearers.append(self.headers.get('Authorization'))
            if mock.redirect:
                self.send_response(302)
                self.send_header('Location', mock.redirect)
                self.send_header('Content-Length', '0')
                return self.end_headers()
            if mock.key and self.headers.get('Authorization') != 'Bearer ' + mock.key:
                return self._json({'error': 'unauthorized'}, mock.refusal)
            if self.path == '/api/v1/models/user':
                return self._account_models()
            reply = ROUTES.get(self.path.partition('?')[0])
            self._json(reply, 200 if reply else 404)

        def _account_models(self):
            if not self.headers.get('Authorization'):
                return self._json({'error': 'unauthorized'}, 401)
            listed = ROUTES['/api/v1/models']['data']
            usable = [m for m in listed if mock.account is None or m['id'] in mock.account]
            self._json({'data': [_without_benchmarks(m) for m in usable]}, 200)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')
            mock.requests.append(self.path + ' ' + str(body.get('model')))
            mock.bearers.append(self.headers.get('Authorization'))
            reply = OLLAMA_SHOW.get(body.get('model')) if self.path == '/api/show' else None
            self._json(reply, 200 if reply else 404)

        def _json(self, reply, status):
            if mock.fail:
                reply, status = {'error': 'down'}, 500
            data = json.dumps(reply if reply is not None else {'error': 'not found'}).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    return Handler
