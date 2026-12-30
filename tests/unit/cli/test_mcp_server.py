import json
import os
import socketserver
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler

import pytest

APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', 'app')
sys.path.insert(0, APP)

from devbox.cli import mcp_server  # noqa: E402

TOOLS = {'notes_read', 'notes_append', 'open_url', 'msg_send', 'msg_inbox', 'session_spawn', 'session_succeed', 'session_kill', 'session_wait', 'session_prompts', 'session_prompt_answer', 'session_set',
         'widget_get', 'widget_patch', 'needs_add', 'needs_list', 'needs_done', 'todo_add', 'todo_list', 'todo_start', 'todo_done', 'todo_block', 'todo_complete', 'board_show', 'board_order', 'board_dep',
         'journal_add', 'journal_list', 'journal_import', 'handoff_write', 'handoff_show', 'ci_wait', 'merge_ok', 'session_watch', 'session_attention', 'provider_models'}


class FakeControl(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def __init__(self, path):
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def address_string(self):
                return 'unix'

            def log_message(self, *a):
                pass

            def respond(self, body):
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                outer.requests.append((self.path, data))
                if self.path.endswith('/notes-command'):
                    self.respond({'content': 'my notes\n'})
                elif self.path.endswith('/msg-send'):
                    self.respond({'delivered': [{'to': data['to'], 'id': 7, 'delivery': 'queued'}]})
                elif self.path.endswith('/spawn'):
                    self.respond({'name': 'child', 'url': 'http://x/view/child'})
                elif self.path.endswith('/wait'):
                    self.respond({'reached': True, 'states': {n: data['state'] for n in data['names']}, 'unknown': []})
                else:
                    self.respond({'ok': True})

        super().__init__(path, Handler)


@pytest.fixture
def control(short_dir):
    server = FakeControl(os.path.join(short_dir, 'c.sock'))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def run_server(messages, tmp_path, session=True, socket=None):
    env = {'PATH': os.environ['PATH'], 'DEVBOX_STATE_DIR': str(tmp_path),
           'DEVBOX_SOCKET': socket or str(tmp_path / 'missing.sock')}
    if session:
        env.update({'ZELLIJ_SESSION_NAME': 's1', 'ZELLIJ_PANE_ID': '3'})
    stdin = ''.join(m if isinstance(m, str) else json.dumps(m) + '\n' for m in messages)
    out = subprocess.run([sys.executable, os.path.join(APP, 'mcp_server.py')], input=stdin, env=env,
                         capture_output=True, text=True, timeout=30, cwd=str(tmp_path))
    assert out.returncode == 0, out.stderr
    return [json.loads(line) for line in out.stdout.splitlines()]


def rpc(ident, method, **params):
    return {'jsonrpc': '2.0', 'id': ident, 'method': method, 'params': params}


def call(ident, tool, **arguments):
    return rpc(ident, 'tools/call', name=tool, arguments=arguments)


def result_text(response):
    return response['result']['content'][0]['text']


def test_tool_schemas():
    tools = mcp_server.tool_table()
    assert set(tools) == TOOLS
    for tool in tools.values():
        assert tool['description']
        schema = tool['inputSchema']
        assert schema['type'] == 'object' and schema['additionalProperties'] is False
        assert set(schema['required']) <= set(schema['properties'])
    assert tools['notes_append']['inputSchema']['required'] == ['text']
    assert tools['msg_send']['inputSchema']['required'] == ['to', 'text']
    assert 'blocker' in tools['msg_send']['inputSchema']['properties']['kind']['enum']
    assert tools['open_url']['inputSchema']['required'] == ['url']


def test_initialize_and_list(tmp_path):
    init, listed = run_server([rpc(1, 'initialize', protocolVersion='2025-03-26'),
                               {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
                               rpc(2, 'tools/list')], tmp_path)
    assert init['result']['protocolVersion'] == '2025-03-26'
    assert init['result']['capabilities'] == {'tools': {}}
    assert {t['name'] for t in listed['result']['tools']} == TOOLS
    assert all('handler' not in t for t in listed['result']['tools'])


def test_round_trip_against_control_socket(tmp_path, control):
    responses = run_server([
        call(1, 'notes_read'),
        call(2, 'notes_append', text='hello'),
        call(3, 'open_url', url='https://example.com', target='local'),
        call(4, 'msg_send', to='parent', text='done', kind='done'),
        call(5, 'session_spawn', name='child', worktree='feat/x', prompt='go'),
    ], tmp_path, socket=control.server_address)
    assert [r['result']['isError'] for r in responses] == [False] * 5
    assert result_text(responses[0]) == 'my notes\n'
    assert result_text(responses[1]) == 'appended'
    assert json.loads(result_text(responses[3]))['delivered'][0]['id'] == 7
    paths = [p for p, _ in control.requests]
    assert paths == ['/api/sessions/s1/notes-command', '/api/sessions/s1/notes-command',
                     '/api/sessions/s1/open', '/api/sessions/s1/msg-send', '/api/sessions/s1/spawn']
    sent = [d for _, d in control.requests]
    assert sent[1] == {'action': 'append', 'content': 'hello'}
    assert sent[2] == {'url': 'https://example.com', 'target': 'local'}
    assert sent[3] == {'from_pane': '3', 'to': 'parent', 'kind': 'done', 'body': 'done'}
    assert sent[4]['pane'] == '3' and sent[4]['worktree'] == 'feat/x' and sent[4]['prompt'] == 'go'
    assert 'agent' not in sent[4]


def test_session_set_sends_only_the_named_fields(tmp_path, control):
    responses = run_server([call(1, 'session_set', title='Billing', issue='acme/web#9', add_pr=['acme/web#12']),
                            call(2, 'session_set', issue=''), call(3, 'session_set', remove_pr=['acme/web#12'])],
                           tmp_path, socket=control.server_address)
    assert [r['result']['isError'] for r in responses] == [False] * 3
    assert [p for p, _ in control.requests] == ['/api/sessions/s1/session-set'] * 3
    assert [d for _, d in control.requests] == [
        {'title': 'Billing', 'issue': 'acme/web#9', 'add_pr': ['acme/web#12']}, {'issue': ''},
        {'remove_pr': ['acme/web#12']}]


def test_session_set_rejects_wrong_types(tmp_path):
    responses = run_server([call(1, 'session_set', add_pr='acme/web#1'), call(2, 'session_set', title=5)], tmp_path)
    assert all(r['result']['isError'] for r in responses)
    assert 'add_pr must be a list' in result_text(responses[0])


def test_msg_inbox_reads_state(tmp_path):
    from devbox.messaging import messages
    old = os.environ.get('DEVBOX_STATE_DIR')
    os.environ['DEVBOX_STATE_DIR'] = str(tmp_path)
    try:
        messages.deliver('s1', {'session': 's2', 'pane': '1'}, None, 'question', 'which port?')
    finally:
        if old is None:
            os.environ.pop('DEVBOX_STATE_DIR')
        else:
            os.environ['DEVBOX_STATE_DIR'] = old
    (response,) = run_server([call(1, 'msg_inbox', unread=True)], tmp_path)
    assert response['result']['isError'] is False
    (message,) = json.loads(result_text(response))
    assert message['body'] == 'which port?' and message['kind'] == 'question' and not message['read_at']


def test_outside_a_session_is_a_tool_error(tmp_path):
    responses = run_server([call(1, 'notes_read'), call(2, 'msg_inbox'), rpc(3, 'ping')], tmp_path, session=False)
    for response in responses[:2]:
        assert response['result']['isError'] is True
        assert 'cannot detect current devbox session' in result_text(response)
    assert responses[2]['result'] == {}


def test_bad_arguments_are_tool_errors(tmp_path):
    responses = run_server([call(1, 'notes_append'), call(2, 'msg_send', to='parent', text='x', kind='nope'),
                            call(3, 'session_spawn', cwd='/a', worktree='b')], tmp_path)
    assert all(r['result']['isError'] for r in responses)
    assert 'text must be' in result_text(responses[0])
    assert 'kind must be one of' in result_text(responses[1])


def test_protocol_errors(tmp_path):
    responses = run_server(['not json\n', rpc(1, 'nope'), call(2, 'missing'),
                            rpc(3, 'tools/call', name='notes_read', arguments=[])], tmp_path)
    assert responses[0]['error']['code'] == -32700
    assert responses[1]['error']['code'] == -32601
    assert responses[2]['error']['code'] == -32602
    assert responses[3]['error']['code'] == -32602


def test_session_spawn_schema_has_effort_enum(tmp_path):
    _, listed = run_server([rpc(1, 'initialize', protocolVersion='2025-03-26'), rpc(2, 'tools/list')], tmp_path)
    tool = next(t for t in listed['result']['tools'] if t['name'] == 'session_spawn')
    assert tool['inputSchema']['properties']['effort']['enum'] == ['off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max']


def test_spawn_and_succeed_take_a_provider(tmp_path):
    _, listed = run_server([rpc(1, 'initialize', protocolVersion='2025-03-26'), rpc(2, 'tools/list')], tmp_path)
    tools = {t['name']: t for t in listed['result']['tools']}
    assert 'provider' in tools['session_spawn']['inputSchema']['properties']
    assert 'provider' in tools['session_succeed']['inputSchema']['properties']
    assert 'provider' in mcp_server.SPAWN_FIELDS


def test_spawn_and_succeed_offer_the_pi_agent(tmp_path):
    _, listed = run_server([rpc(1, 'initialize', protocolVersion='2025-03-26'), rpc(2, 'tools/list')], tmp_path)
    tools = {t['name']: t for t in listed['result']['tools']}
    assert tools['session_spawn']['inputSchema']['properties']['agent']['enum'] == ['claude', 'codex', 'pi']
    assert tools['session_succeed']['inputSchema']['properties']['agent']['enum'] == ['claude', 'codex', 'pi']


def test_provider_models_asks_for_the_callers_candidates(tmp_path, control):
    reply, = run_server([call(1, 'provider_models', provider='or')], tmp_path, socket=control.server_address)
    assert not reply['result']['isError'] and control.requests == [('/api/sessions/s1/models', {'provider': 'or'})]


def test_session_kill_sends_restricted_request(tmp_path, control):
    (r1, r2, r3) = run_server([call(1, 'session_kill', names=['kid']), call(2, 'session_kill', names=['s1']),
                               call(3, 'session_kill', names=[])], tmp_path, socket=control.server_address)
    assert not r1['result']['isError'] and not r2['result']['isError'] and r3['result']['isError']
    assert control.requests[0] == ('/api/sessions/s1/kill', {'names': ['kid'], 'self': False})
    assert control.requests[1][1]['self'] is True


def test_session_succeed_writes_the_hand_off_then_asks_for_a_successor(monkeypatch):
    from devbox.cli import cli
    calls = []
    monkeypatch.setattr(cli, 'current_session', lambda *a: {'session': 'pm'})
    monkeypatch.setattr(cli, 'invoke', lambda s, op, args: calls.append((op, args.get('action'))) or (
        {'items': args.get('items', [])} if op == 'widget' and args['action'] in ('get', 'set')
        else {'changes': [{'after': {'id': 'j1'}}]} if op == 'widget' else {'successor': 'pm-2'}))
    tools = mcp_server.tool_table()
    result = mcp_server.call_tool(tools, 'session_succeed', {'goal': 'g', 'notes': 'n'})
    assert not result['isError'] and json.loads(result['content'][0]['text']) == {'successor': 'pm-2'}
    assert calls[-1] == ('succeed', None) and ('widget', 'set') in calls
    assert mcp_server.call_tool(tools, 'session_succeed', {})['isError']  # no hand-off: the get returns no status block


def test_session_wait_sends_wait_request(tmp_path, control):
    (r1, r2) = run_server([call(1, 'session_wait', names=['kid'], state='done', timeout_seconds=5),
                           call(2, 'session_wait', names=['kid'], state='busy')], tmp_path, socket=control.server_address)
    assert not r1['result']['isError'] and r2['result']['isError']
    path, data = control.requests[0]
    assert path == '/api/sessions/s1/wait' and data['names'] == ['kid'] and data['state'] == 'done'


def test_session_prompts_reads_through_the_prompts_operation(monkeypatch):
    from devbox.cli import cli
    calls = []
    monkeypatch.setattr(cli, 'current_session', lambda *a: {'session': 'pm'})
    monkeypatch.setattr(cli, 'invoke', lambda *a: calls.append(a) or {'prompts': {'kid': []}})
    tools = mcp_server.tool_table()
    result = mcp_server.call_tool(tools, 'session_prompts', {'child': 'kid'})
    assert not result['isError'] and json.loads(result['content'][0]['text']) == {'kid': []}
    assert calls == [('pm', 'prompts', {'child': 'kid'})]
    assert mcp_server.call_tool(tools, 'session_prompts', {'child': ''})['isError']


def test_session_prompt_answer_goes_through_the_prompt_answer_operation(monkeypatch):
    from devbox.cli import cli
    calls = []
    monkeypatch.setattr(cli, 'current_session', lambda *a: {'session': 'pm'})
    monkeypatch.setattr(cli, 'invoke', lambda *a: calls.append(a) or {'result': 'delivered', 'prompt_type': 'plan'})
    tools = mcp_server.tool_table()
    result = mcp_server.call_tool(tools, 'session_prompt_answer', {'child': 'kid', 'prompt_id': '0-3', 'choice': 'yes_auto'})
    assert not result['isError'] and json.loads(result['content'][0]['text'])['result'] == 'delivered'
    assert calls == [('pm', 'prompt-answer', {'child': 'kid', 'prompt_id': '0-3', 'choice': 'yes_auto', 'text': None})]
    assert mcp_server.call_tool(tools, 'session_prompt_answer', {'child': 'kid', 'prompt_id': '0-3',
                                                                  'choice': 'feedback'})['isError']
    assert mcp_server.call_tool(tools, 'session_prompt_answer', {'child': 'kid', 'prompt_id': '0-3',
                                                                  'choice': 'feedback', 'text': 42})['isError']


def test_ci_wait_starts_a_wait_through_the_wait_ci_operation(monkeypatch):
    from devbox.cli import cli
    calls = []
    monkeypatch.setattr(cli, 'current_session', lambda *a: {'session': 'c1', 'pane': '2'})
    monkeypatch.setattr(cli, 'invoke', lambda *a: calls.append(a) or {'wait': {'ref': 'o/r#5'}})
    tools = mcp_server.tool_table()
    result = mcp_server.call_tool(tools, 'ci_wait', {'pr': 'o/r#5', 'timeout': '30m'})
    assert not result['isError']
    assert calls == [('c1', 'wait-ci', {'action': 'add', 'pr': 'o/r#5', 'timeout': 1800.0, 'pane': '2'})]
    mcp_server.call_tool(tools, 'ci_wait', {'action': 'list'})
    assert calls[-1] == ('c1', 'wait-ci', {'action': 'list', 'pane': '2'})


def test_merge_ok_gives_and_revokes_through_the_merge_ok_operation(monkeypatch):
    from devbox.cli import cli
    calls = []
    monkeypatch.setattr(cli, 'current_session', lambda *a: {'session': 'pm'})
    monkeypatch.setattr(cli, 'invoke', lambda *a: calls.append(a) or {'ok': True})
    tools = mcp_server.tool_table()
    assert not mcp_server.call_tool(tools, 'merge_ok', {'pr': 'o/r#5', 'sha': 'a1b2c3d'})['isError']
    assert not mcp_server.call_tool(tools, 'merge_ok', {'pr': 'o/r#5', 'revoke': True})['isError']
    assert calls == [('pm', 'merge-ok', {'pr': 'o/r#5', 'sha': 'a1b2c3d'}),
                     ('pm', 'merge-ok', {'pr': 'o/r#5', 'revoke': True})]
    assert mcp_server.call_tool(tools, 'merge_ok', {'pr': 'o/r#5'})['isError']


def test_session_watch_starts_lists_and_cancels_watches_through_the_watch_operation(monkeypatch):
    from devbox.cli import cli
    calls = []
    monkeypatch.setattr(cli, 'current_session', lambda *a: {'session': 'c1', 'pane': '2'})
    monkeypatch.setattr(cli, 'invoke', lambda *a: calls.append(a) or {'watch': {}})
    tools = mcp_server.tool_table()
    result = mcp_server.call_tool(tools, 'session_watch', {'what': 'run', 'target': 'o/r', 'workflow': 'release',
                                                           'ref': 'v1.4.0', 'until': 'completed', 'timeout': '1h'})
    assert not result['isError']
    assert calls == [('c1', 'watch', {'action': 'add', 'pane': '2', 'timeout': 3600.0, 'what': 'run', 'target': 'o/r',
                                      'until': 'completed', 'workflow': 'release', 'ref': 'v1.4.0'})]
    mcp_server.call_tool(tools, 'session_watch', {'action': 'cancel', 'ids': ['abc']})
    assert calls[-1] == ('c1', 'watch', {'action': 'cancel', 'pane': '2', 'ids': ['abc']})


def test_watch_for_another_session_never_sends_the_callers_pane(monkeypatch):
    from devbox.cli import cli
    calls = []
    monkeypatch.setenv('ZELLIJ_PANE_ID', '7')
    monkeypatch.setattr(cli, 'current_session', lambda *a: {'session': 'other', 'pane': None})
    monkeypatch.setattr(cli, 'invoke', lambda *a: calls.append(a) or {})
    cli.watch_request('add', 'other', what='pr', target='o/r#5', until='merged')
    assert calls == [('other', 'watch', {'action': 'add', 'what': 'pr', 'target': 'o/r#5', 'until': 'merged'})]


def test_wait_ci_for_another_session_never_sends_the_callers_pane(monkeypatch):
    from devbox.cli import cli
    calls = []
    monkeypatch.setenv('ZELLIJ_PANE_ID', '7')
    monkeypatch.setattr(cli, 'current_session', lambda *a: {'session': 'other', 'pane': None})
    monkeypatch.setattr(cli, 'invoke', lambda *a: calls.append(a) or {})
    cli.wait_ci_request('add', 'o/r#5', session='other')
    assert calls == [('other', 'wait-ci', {'action': 'add', 'pr': 'o/r#5'})]


def test_every_mcp_tool_is_in_the_telemetry_catalog():
    from devbox.store import telemetry_catalog
    assert {name for name, *_ in mcp_server._tools()} <= set(telemetry_catalog.MCP_TOOLS)


def test_a_tool_call_names_the_tool_in_the_command_header(monkeypatch):
    from devbox.cli import cli
    monkeypatch.setenv('DEVBOX_CLIENT', 'mcp')
    seen = []
    tools = {'notes_read': {'handler': lambda arguments: seen.append((cli.client(), cli.command())) or 'x'}}
    mcp_server.call_tool(tools, 'notes_read', {})
    assert seen == [('mcp', 'notes_read')] and cli.command() is None
