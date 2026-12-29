"""A session's terminal is served by the ttyd its own gateway started, whatever else holds the ports."""
import asyncio
import contextlib
import http.server
import socket
import sys
import threading
from pathlib import Path

import aiohttp
import pytest
from aiohttp.test_utils import TestClient, TestServer

from devbox.gateway import server
from devbox.runtime import runtime
from devbox.store import devbox_store as store
from devbox.store import settings_registry

FIRST, LAST = 7690, 7789
ENDED = 'This session has ended or was replaced.'

# Binds -p like ttyd (and exits when it cannot), and answers only under its base path -b.
FAKE_TTYD = '''#!{python}
import http.server, os, sys, time

port, base = int(sys.argv[sys.argv.index('-p') + 1]), sys.argv[sys.argv.index('-b') + 1]
if os.environ.get('FAKE_TTYD_SILENT'):
    time.sleep(60)


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        ours = self.path.startswith(base + '/')
        moved = ours and self.path.endswith('/moved')
        self.send_response(302 if moved else 200 if ours else 404)
        if moved:
            self.send_header('Location', base + '/')
        self.end_headers()
        self.wfile.write(('ttyd of %s %s' % (os.environ['DEVBOX_STATE_DIR'], self.path)).encode())

    def log_message(self, *args):
        pass


http.server.HTTPServer(('127.0.0.1', port), Handler).serve_forever()
'''


class _Foreign(http.server.BaseHTTPRequestHandler):
    """Another gateway's ttyd: it accepts connections, and knows no path of this gateway's."""

    def do_GET(self):
        self.send_response(404)
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def gateway(state, monkeypatch):
    """A real Runtime whose ttyd is the fake, with no zellij behind it."""
    ttyd = state / 'ttyd'
    ttyd.write_text(FAKE_TTYD.format(python=sys.executable))
    ttyd.chmod(0o755)
    monkeypatch.setenv('DEVBOX_TTYD', str(ttyd))
    monkeypatch.delenv('DEVBOX_CONFIG', raising=False)
    monkeypatch.setenv('HOME', str(state))
    monkeypatch.setattr(Path, 'home', lambda: state)
    (state / '.config/devbox').mkdir(parents=True)
    monkeypatch.setattr(runtime.child_session, 'can_watch', lambda: False)
    real = settings_registry.get
    monkeypatch.setattr(runtime.settings_registry, 'get',
                        lambda key, env=None: str(state) if key == 'general.workspace' else real(key, env))
    return runtime.Runtime()


@contextlib.contextmanager
def held(port):
    """PORT has a foreign listener; one that was there already (a live gateway's) counts."""
    try:
        foreign = http.server.HTTPServer(('127.0.0.1', port), _Foreign)
    except OSError:
        yield
        return
    threading.Thread(target=foreign.serve_forever, daemon=True).start()
    try:
        yield
    finally:
        foreign.shutdown()
        foreign.server_close()


def free_port():
    for port in range(LAST, FIRST, -1):
        with socket.socket() as probe, contextlib.suppress(OSError):
            probe.bind(('127.0.0.1', port))
            return port
    pytest.skip('no free terminal port')


def lowest_free_port():
    for port in range(FIRST, LAST + 1):
        with socket.socket() as probe, contextlib.suppress(OSError):
            probe.bind(('127.0.0.1', port))
            return port
    pytest.skip('no free terminal port')


@contextlib.asynccontextmanager
async def dashboard(rt):
    app = server.create_app(rt)
    async with TestClient(TestServer(app), headers={'Authorization': 'Bearer ' + app['token']}) as client:
        yield client


def record(rt, name, port, cwd):
    rt.sessions[name] = {'name': name, 'port': port, 'connection': 'disconnected', 'environment': 'local',
                         'target': {'type': 'local'}, 'cwd': str(cwd), 'started_at': 1}


@pytest.mark.asyncio
async def test_a_new_session_skips_a_port_another_program_holds(gateway, state):
    with held(FIRST):
        try:
            entry = await gateway.ensure('a', 'local', str(state))
            assert entry['connection'] == 'connected' and entry['port'] != FIRST
        finally:
            await gateway.disconnect('a')


@pytest.mark.asyncio
async def test_a_session_whose_recorded_port_is_taken_gets_another(gateway, state):
    port = free_port()
    record(gateway, 'a', port, state)
    with held(port):
        try:
            entry = await gateway.ensure('a', 'local', str(state))
            assert entry['connection'] == 'connected' and entry['port'] != port
            assert gateway.sessions['a']['port'] == entry['port']
        finally:
            await gateway.disconnect('a')


@pytest.mark.asyncio
async def test_a_session_keeps_its_recorded_port_while_it_is_free(gateway, state):
    port = free_port()
    record(gateway, 'a', port, state)
    try:
        assert (await gateway.ensure('a', 'local', str(state)))['port'] == port
    finally:
        await gateway.disconnect('a')


@pytest.mark.asyncio
async def test_another_programs_answer_never_connects_a_session(gateway, state, monkeypatch):
    from devbox.runtime import terminal_ports
    port = free_port()
    record(gateway, 'a', port, state)
    monkeypatch.setenv('FAKE_TTYD_SILENT', '1')  # ours is up but serves nothing
    monkeypatch.setattr(runtime, 'TERMINAL_START_SECONDS', 1)
    with held(port):
        monkeypatch.setattr(terminal_ports, 'taken', lambda port: False)
        with pytest.raises(RuntimeError, match='timed out'):
            await gateway.ensure('a', 'local', str(state))
    assert gateway.sessions['a']['connection'] == 'failed' and not gateway.children


@pytest.mark.asyncio
async def test_a_port_lost_between_the_check_and_ttyds_bind_is_passed_over(gateway, state, monkeypatch):
    from devbox.runtime import terminal_ports
    port = free_port()
    record(gateway, 'a', port, state)
    real, checks = terminal_ports.taken, []

    def free_at_first(candidate):
        checks.append(candidate)
        return False if checks == [port] else real(candidate)
    monkeypatch.setattr(terminal_ports, 'taken', free_at_first)
    with held(port):
        try:
            entry = await gateway.ensure('a', 'local', str(state))
            assert entry['connection'] == 'connected' and entry['port'] != port
        finally:
            await gateway.disconnect('a')


@pytest.mark.asyncio
async def test_no_free_port_names_the_recorded_one(gateway, state, monkeypatch):
    from devbox.runtime import terminal_ports
    record(gateway, 'a', 7695, state)
    monkeypatch.setattr(terminal_ports, 'taken', lambda port: True)
    with pytest.raises(ValueError, match='7690 to 7789.*7695'):
        await gateway.ensure('a', 'local', str(state))


@pytest.mark.asyncio
async def test_the_proxy_reaches_only_this_gateways_ttyd(gateway, state):
    try:
        entry = await gateway.ensure('a', 'local', str(state))
        app = server.create_app(gateway)
        async with TestClient(TestServer(app), headers={'Authorization': 'Bearer ' + app['token']}) as client:
            url = '/s/%s/token' % entry['uid']
            reply = await client.get(url)
            assert reply.status == 200 and str(state) in await reply.text()
            gateway.children['a'].terminate()
            await gateway.children['a'].wait()
            entry['connection'] = 'connected'  # before anything noticed that ttyd died
            with held(entry['port']):
                assert (await client.get(url)).status == 404
    finally:
        await gateway.disconnect('a')


@pytest.mark.asyncio
async def test_a_recorded_port_that_is_about_to_be_free_is_waited_for(gateway, state):
    port = free_port()
    record(gateway, 'a', port, state)
    previous = socket.socket()  # the session's previous ttyd, still exiting
    previous.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    previous.bind(('127.0.0.1', port))
    previous.listen()
    asyncio.get_running_loop().call_later(.5, previous.close)
    try:
        assert (await gateway.ensure('a', 'local', str(state)))['port'] == port
    finally:
        previous.close()
        await gateway.disconnect('a')


@pytest.mark.asyncio
async def test_the_base_path_stays_out_of_responses_and_saved_state(gateway, state, caplog):
    try:
        entry = await gateway.ensure('a', 'local', str(state))
        secret = gateway.terminal_base('a').rpartition('-')[2]
        address = '/s/%s/' % entry['uid']
        async with dashboard(gateway) as client:
            redirect = await client.get(address + 'moved', allow_redirects=False)
            assert redirect.status == 502 and 'Location' not in redirect.headers
            with pytest.raises(aiohttp.WSServerHandshakeError) as refused:  # the fake speaks no websocket
                await client.ws_connect(address + 'ws')
            assert refused.value.status == 502
            listing = await (await client.get('/api/sessions')).text()
        saved = [path.read_text() for path in (state / 'state').glob('*.json')]
        assert saved and not any(secret in text for text in [listing, caplog.text, *saved])
    finally:
        await gateway.disconnect('a')


async def assert_refused(client, address):
    """ADDRESS reaches no ttyd, and both a fresh load and an open page's reconnect are told why."""
    reply = await client.get(address + 'token')
    assert reply.status == 410 and ENDED in await reply.text()
    async with client.ws_connect(address + 'ws', protocols=['tty']) as ws:
        assert await ws.receive_bytes(timeout=5) == b'0' + ENDED.encode()
        assert (await ws.receive(timeout=5)).data == aiohttp.WSCloseCode.OK


@pytest.mark.asyncio
@pytest.mark.parametrize('restarted', [False, True])
async def test_a_page_of_an_ended_session_never_reaches_the_next_one_on_its_port(gateway, state, restarted):
    """A page left open reconnects by itself, and would type into whoever got the port."""
    ended = await gateway.ensure('a', 'local', str(state))
    ended_uid = store.ensure_uid('a')
    await gateway.kill('a', end_zellij=False)
    after = runtime.Runtime() if restarted else gateway
    try:
        entry = await after.ensure('a', 'local', str(state))  # the same name, so only the uid differs
        assert entry['port'] == ended['port']
        record(after, 'unrecorded', ended['port'], state)  # an entry without a uid answers to no address
        async with dashboard(after) as client:
            for address in ('/s/%d/' % (ended['port'] - FIRST), '/s/%s/' % ended_uid):
                await assert_refused(client, address)
            reply = await client.get('/s/%s/token' % store.ensure_uid('a'))
            assert reply.status == 200 and str(state) in await reply.text()
    finally:
        await after.disconnect('a')


@pytest.mark.asyncio
async def test_a_session_saved_without_a_uid_gets_one_when_it_is_restored(gateway, state):
    await gateway.ensure('a', 'local', str(state))
    await gateway.disconnect('a')
    del gateway.sessions['a']['uid']
    entry = await gateway.ensure('a', 'local', str(state))
    try:
        assert entry['uid'] == store.ensure_uid('a')
        assert gateway.session_of_uid(entry['uid']) == ('a', entry)
    finally:
        await gateway.disconnect('a')


def test_sessions_saved_without_a_uid_are_known_by_it_after_a_restart(gateway, state):
    record(gateway, 'a', 7695, state)
    uid = store.ensure_uid('a', create=True)
    gateway.save()
    assert runtime.Runtime().session_of_uid(uid)[0] == 'a'
