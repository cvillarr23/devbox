"""The read-only terminal listener behind the PM workspace's inline view."""
import asyncio
import os
import sys
from pathlib import Path

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import peek
import runtime
import server

FAKE_TTYD = '''#!/usr/bin/env python3
import http.server, sys
a = sys.argv
open(a[a.index("-p") + 1] + ".args", "w").write(" ".join(a[1:]))
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # like ttyd: its page gzipped when the client takes gzip
        body = b"read-only terminal " + self.path.encode()
        self.send_response(200)
        if "gzip" in self.headers.get("Accept-Encoding", ""):
            import gzip; body = gzip.compress(body); self.send_header("Content-Encoding", "gzip")
        self.end_headers(); self.wfile.write(body)
    def log_message(self, *args): pass
http.server.HTTPServer(("127.0.0.1", int(a[a.index("-p") + 1])), H).serve_forever()
'''


@pytest.fixture
def ttyd(tmp_path, monkeypatch):
    path = tmp_path / 'ttyd'
    path.write_text(FAKE_TTYD)
    path.chmod(0o755)
    monkeypatch.setenv('DEVBOX_TTYD', str(path))
    monkeypatch.chdir(tmp_path)  # the fake writes <port>.args here
    return tmp_path


@pytest_asyncio.fixture
async def client(tmp_path, monkeypatch, ttyd):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    monkeypatch.setenv('DEVBOX_CONFIG', str(tmp_path / 'config.toml'))
    rt = runtime.Runtime()
    rt.sessions['kid'] = {'name': 'kid', 'port': 7690, 'connection': 'connected', 'environment': 'local',
                          'target': {'type': 'local'}, 'cwd': '/', 'started_at': 1}
    app = server.create_app(rt)
    async with TestClient(TestServer(app), headers={'Authorization': 'Bearer ' + app['token']}) as http:
        yield http, rt
    await rt.peeks.close_all()


@pytest.mark.asyncio
async def test_peek_starts_a_listener_without_the_writable_flag_and_proxies_it(client, ttyd):
    http, rt = client
    origin = {'Origin': 'http://%s:%s' % (http.server.host, http.server.port)}
    res = await http.post('/api/sessions/kid/peek', json={}, headers=origin)
    path = (await res.json())['path']
    assert res.status == 200 and path.startswith('/ro/')
    port = peek.PORT_START + int(path.split('/')[2])
    args = (ttyd / f'{port}.args').read_text()
    assert '-W' not in args.split() and f'-b /ro/{port - peek.PORT_START}' in args and args.endswith('kid')
    page = await http.get(path)
    assert page.status == 200 and (await page.text()).startswith('read-only terminal /ro/')
    assert page.headers['Content-Encoding'] == 'gzip'  # passed through, not inflated by the proxy
    plain = await http.get(path, headers={'Accept-Encoding': 'identity'})
    assert 'Content-Encoding' not in plain.headers and (await plain.text()).startswith('read-only terminal /ro/')
    again = await http.post('/api/sessions/kid/peek', json={}, headers=origin)
    assert (await again.json())['path'] == path  # a renewal, not a second listener
    assert len(rt.peeks.listeners) == 1


@pytest.mark.asyncio
async def test_peek_is_dashboard_only(client):
    http, rt = client
    res = await http.post('/api/sessions/kid/peek', json={})  # no Origin header
    assert res.status == 403
    assert not rt.peeks.listeners


@pytest.mark.asyncio
async def test_peek_refuses_a_disconnected_session_and_a_closed_slot(client):
    http, rt = client
    origin = {'Origin': 'http://%s:%s' % (http.server.host, http.server.port)}
    rt.sessions['kid']['connection'] = 'disconnected'
    assert (await http.post('/api/sessions/kid/peek', json={}, headers=origin)).status == 400
    assert (await http.get('/ro/3/')).status == 503


@pytest.mark.asyncio
async def test_unrenewed_listeners_are_reaped_and_disconnect_stops_them(client, monkeypatch):
    http, rt = client
    await rt.peeks.open('kid')
    proc = rt.peeks.listeners['kid']['proc']
    await rt.peeks.reap()
    assert 'kid' in rt.peeks.listeners  # renewed just now
    rt.peeks.listeners['kid']['seen'] -= peek.IDLE + 1
    await rt.peeks.reap()
    assert not rt.peeks.listeners and proc.returncode is not None
    await rt.peeks.open('kid')
    proc = rt.peeks.listeners['kid']['proc']
    await rt.disconnect('kid')
    assert not rt.peeks.listeners and proc.returncode is not None


def test_the_command_is_never_writable(monkeypatch):
    for ttyd in ('ttyd', '/opt/x/ttyd'):
        monkeypatch.setenv('DEVBOX_TTYD', ttyd)
        cmd = peek.command('kid', peek.PORT_START + 3)
        assert cmd[0] == ttyd and 'kid' == cmd[-1]
        assert '-W' not in cmd and '--writable' not in cmd
        assert cmd[cmd.index('-i') + 1] == '127.0.0.1'  # loopback only, behind the proxy


@pytest.mark.asyncio
async def test_a_full_terminal_viewer_and_the_peek_never_run_together(client):
    """A Zellij session is sized to its smallest client: the peek must not shrink the full terminal."""
    http, rt = client
    origin = {'Origin': 'http://%s:%s' % (http.server.host, http.server.port)}
    slot = (await (await http.post('/api/sessions/kid/peek', json={}, headers=origin)).json())['path']
    assert 'kid' in rt.peeks.listeners
    # a full-terminal websocket connects (the writable ttyd is absent, so the upstream refuses it)
    with pytest.raises(Exception):
        await http.ws_connect('/s/0/ws', protocols=['tty'])
    assert 'kid' not in rt.peeks.listeners, 'the full terminal closed the peek'
    rt.viewers['kid'] = 1  # while a viewer is attached the peek is refused
    res = await http.post('/api/sessions/kid/peek', json={}, headers=origin)
    assert res.status == 400 and 'full terminal is open' in (await res.json())['error']
    assert not rt.peeks.listeners
    rt.viewers['kid'] = 0
    assert (await http.post('/api/sessions/kid/peek', json={}, headers=origin)).status == 200
    assert slot.startswith('/ro/')


def test_a_remote_session_attaches_through_its_transport(tmp_path, monkeypatch):
    """terminal.py is the peek's command too: for an ssh session it execs ssh -tt ... attach NAME."""
    import json, subprocess
    state = tmp_path / 'state'
    state.mkdir()
    (state / 'runtime.json').write_text(json.dumps({'far': {'name': 'far', 'cwd': '/w', 'target': {'type': 'ssh', 'host': 'box'}}}))
    bindir = tmp_path / 'bin'
    bindir.mkdir()
    out = tmp_path / 'argv'
    (bindir / 'ssh').write_text('#!/bin/sh\nprintf "%s\\n" "$@" > ' + str(out) + '\n')
    (bindir / 'ssh').chmod(0o755)
    env = {**os.environ, 'DEVBOX_STATE_DIR': str(state), 'PATH': str(bindir) + os.pathsep + os.environ['PATH']}
    subprocess.run([sys.executable, str(Path(peek.__file__).with_name('terminal.py')), 'far'], env=env, check=True)
    argv = out.read_text().split('\n')
    assert '-tt' in argv and 'box' in argv
    assert 'attach far /w' in argv[-2] or ('attach' in argv[-2] and 'far' in argv[-2])


def test_terminals_never_ask_before_leaving():
    args = peek.command('kid', peek.PORT_START)
    i = args.index('-t')
    assert args[i + 1] == 'disableLeaveAlert=true'
