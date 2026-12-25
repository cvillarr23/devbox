"""A stand-in provider: the Anthropic Messages API, enough of it for Claude Code to run a turn.

`POST /v1/messages` answers a prompt that contains TOOL_MARKER with a Bash tool_use (TOOL_COMMAND), a tool
result with text, and anything else (titles, the auto-mode check, prompt suggestions) with a short text.
It streams when the request asks to. With `fail_status` every Messages request fails with that status. `/v1/messages/count_tokens` gives a fixed count.

Every request is logged as {path, model, auth, stream, tools, mentions}, where `auth` names the auth headers
sent (`bearer`, `x-api-key`) and never their values, and `mentions` lists which of MARKERS the request's text
contains, so a log can be checked in as a fixture.

Run by hand: `python3 mock_anthropic.py [port]` prints the base URL, then logs one JSON line per request.
"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOOL_MARKER = 'MOCK_TOOL'
TOOL_COMMAND = 'touch mock-tool-ran'  # a write, so Claude Code asks before running it
FINAL_TEXT = 'The command ran.'
PLAIN_TEXT = 'Mock reply.'
MESSAGE_MARKER = 'MOCK_MESSAGE'
MARKERS = (TOOL_MARKER, MESSAGE_MARKER)


class MockProvider:
    """The server on a free local port, run on a daemon thread. `requests` is the log."""

    def __init__(self, port=0, echo=False, fail_status=None):
        self.requests, self.echo, self.fail_status = [], echo, fail_status
        self.server = ThreadingHTTPServer(('127.0.0.1', port), _handler(self))
        self.url = 'http://127.0.0.1:%d' % self.server.server_address[1]

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()

    def note(self, entry):
        self.requests.append(entry)
        if self.echo:
            print(json.dumps(entry), flush=True)


def _handler(mock):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')
            path = self.path.partition('?')[0]
            mock.note(_entry(path, body, self.headers))
            if path == '/v1/messages/count_tokens':
                return self._json({'input_tokens': 1000})
            if path != '/v1/messages':
                return self._json({'type': 'error', 'error': {'type': 'not_found_error', 'message': path}}, 404)
            if mock.fail_status:
                return self._json({'type': 'error', 'error': {'type': 'api_error', 'message': 'mock failure'}}, mock.fail_status)
            message = reply(body)
            if body.get('stream'):
                return self._stream(message)
            return self._json(message)

        def do_GET(self):
            mock.note({'path': self.path.partition('?')[0], 'model': '', 'auth': _auth(self.headers), 'stream': False, 'tools': 0,
                       'mentions': []})
            self._json({'type': 'error', 'error': {'type': 'not_found_error', 'message': self.path}}, 404)

        def _json(self, payload, status=200):
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _stream(self, message):
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.send_header('Cache-Control', 'no-cache')
            self.end_headers()
            for event in events(message):
                self.wfile.write(('event: %s\ndata: %s\n\n' % (event['type'], json.dumps(event))).encode())
                self.wfile.flush()
            self.close_connection = True

    return Handler


def _entry(path, body, headers):
    text = json.dumps(body.get('messages') or [])
    return {'path': path, 'model': body.get('model') or '', 'auth': _auth(headers),
            'stream': bool(body.get('stream')), 'tools': len(body.get('tools') or []),
            'mentions': [m for m in MARKERS if m in text]}


def _auth(headers):
    found = []
    if (headers.get('Authorization') or '').startswith('Bearer '):
        found.append('bearer')
    if headers.get('x-api-key'):
        found.append('x-api-key')
    return found


def reply(body):
    """The whole message the mock sends for a Messages request BODY."""
    users = [m for m in body.get('messages') or [] if m.get('role') == 'user'] or [{}]
    content = users[-1].get('content')
    blocks = content if isinstance(content, list) else [{'type': 'text', 'text': content or ''}]
    if any(b.get('type') == 'tool_result' for b in blocks):
        return _message(body, [{'type': 'text', 'text': FINAL_TEXT}], 'end_turn')
    asks_tool = any(TOOL_MARKER in (b.get('text') or '') for b in blocks if b.get('type') == 'text')
    if asks_tool and any(t.get('name') == 'Bash' for t in body.get('tools') or []):
        use = {'type': 'tool_use', 'id': 'toolu_mock_%d' % len(body.get('messages') or []), 'name': 'Bash',
               'input': {'command': TOOL_COMMAND, 'description': 'Make a file'}}
        return _message(body, [use], 'tool_use')
    return _message(body, [{'type': 'text', 'text': PLAIN_TEXT}], 'end_turn')


def _message(body, content, stop):
    return {'id': 'msg_mock', 'type': 'message', 'role': 'assistant', 'model': body.get('model') or 'mock',
            'content': content, 'stop_reason': stop, 'stop_sequence': None,
            'usage': {'input_tokens': 1000, 'output_tokens': 20, 'cache_creation_input_tokens': 0,
                      'cache_read_input_tokens': 0}}


def events(message):
    """MESSAGE as the server-sent events of a streamed reply."""
    start = {**message, 'content': [], 'stop_reason': None, 'usage': {**message['usage'], 'output_tokens': 1}}
    out = [{'type': 'message_start', 'message': start}]
    for index, block in enumerate(message['content']):
        if block['type'] == 'tool_use':
            out.append({'type': 'content_block_start', 'index': index, 'content_block': {**block, 'input': {}}})
            out.append({'type': 'content_block_delta', 'index': index,
                        'delta': {'type': 'input_json_delta', 'partial_json': json.dumps(block['input'])}})
        else:
            out.append({'type': 'content_block_start', 'index': index, 'content_block': {'type': 'text', 'text': ''}})
            out.append({'type': 'content_block_delta', 'index': index, 'delta': {'type': 'text_delta', 'text': block['text']}})
        out.append({'type': 'content_block_stop', 'index': index})
    out.append({'type': 'message_delta', 'delta': {'stop_reason': message['stop_reason'], 'stop_sequence': None},
                'usage': {'output_tokens': message['usage']['output_tokens']}})
    out.append({'type': 'message_stop'})
    return out


if __name__ == '__main__':
    with MockProvider(int(sys.argv[1]) if len(sys.argv) > 1 else 0, echo=True) as running:
        print(running.url, flush=True)
        threading.Event().wait()
