"""GET /api/viewers and the terminal proxy together: a report on one socket closes a terminal on another."""
import asyncio
import os
import shutil
import tempfile

import aiohttp
import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestServer

from devbox.gateway import server

TERMINAL = '/s/%s/ws' % ('e' * 32)  # session one's terminal, as conftest records it
DESKTOP, PHONE = 'desktop-1', 'phone-001'


@pytest_asyncio.fixture
async def gateway(dashboard, monkeypatch):
    """The dashboard with session `one` connected to a stand-in for ttyd, and the URLs that ttyd was asked for."""
    client, rt = dashboard
    rt.sessions['one']['connection'] = 'connected'
    asked = []

    async def ttyd(request):
        asked.append(str(request.rel_url))
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        async for message in ws:
            await ws.send_str(message.data)
        return ws
    app = web.Application()
    app.router.add_get('/s/7/ws', ttyd)
    upstream = TestServer(app)
    await upstream.start_server()
    connect = aiohttp.ClientSession.ws_connect

    def to_stand_in(self, url, **kwargs):
        return connect(self, str(url).replace('http://127.0.0.1:7697/', str(upstream.make_url('/')), 1), **kwargs)
    monkeypatch.setattr(aiohttp.ClientSession, 'ws_connect', to_stand_in)
    opened, open_socket = [], client.ws_connect

    async def tracked(*args, **kwargs):
        opened.append(await open_socket(*args, **kwargs))
        return opened[-1]
    monkeypatch.setattr(client, 'ws_connect', tracked)
    yield client, asked
    await asyncio.gather(*(socket.close() for socket in opened))  # or the servers wait a minute for each
    while client.app['viewers'].terminals:  # a relay still closing would wait for a stand-in that is gone
        await asyncio.sleep(0.01)
    await upstream.close()


async def _viewer(client, viewer_id, **terminals):
    socket = await client.ws_connect('/api/viewers?viewer=' + viewer_id)
    await socket.send_json({'terminals': terminals})
    return socket, await socket.receive_json(timeout=3)


async def _echoes(terminal):
    await terminal.send_str('hi')
    return (await terminal.receive(timeout=3)).data == 'hi'


@pytest.mark.asyncio
async def test_showing_a_session_closes_the_hidden_terminal_of_another_viewer(gateway):
    client, _ = gateway
    desktop, first = await _viewer(client, DESKTOP, one=False)
    assert first == {'terminals': {'one': 'free'}, 'closed': []}
    hidden = await client.ws_connect(TERMINAL + '?viewer=' + DESKTOP)
    assert await _echoes(hidden)
    phone, _ = await _viewer(client, PHONE, one=True)
    message = await hidden.receive(timeout=3)
    assert (message.type, message.data) == (aiohttp.WSMsgType.CLOSE, 1000)
    assert await desktop.receive_json(timeout=3) == {'terminals': {'one': 'shown'}, 'closed': ['one']}
    shown = await client.ws_connect(TERMINAL + '?viewer=' + PHONE)
    assert await _echoes(shown)
    await phone.send_json({'terminals': {'one': False}})
    assert (await desktop.receive_json(timeout=3))['terminals'] == {'one': 'recent'}


@pytest.mark.asyncio
async def test_a_hidden_open_is_accepted_and_closed_while_another_viewer_shows_it(gateway, monkeypatch):
    client, asked = gateway
    monkeypatch.setattr(server, 'REPORT_WAIT', 0.2)
    await _viewer(client, PHONE, one=True)
    desktop, _ = await _viewer(client, DESKTOP, one=False)
    refused = await client.ws_connect(TERMINAL + '?viewer=' + DESKTOP)
    message = await refused.receive(timeout=3)
    assert (message.type, message.data) == (aiohttp.WSMsgType.CLOSE, 1000)
    assert (await desktop.receive_json(timeout=3))['closed'] == ['one'] and asked == []


@pytest.mark.asyncio
async def test_an_open_that_overtakes_its_pages_report_is_let_through(gateway):
    client, _ = gateway
    await _viewer(client, PHONE, one=True)
    desktop, _ = await _viewer(client, DESKTOP, one=False)
    opening = asyncio.create_task(client.ws_connect(TERMINAL + '?viewer=' + DESKTOP))
    await asyncio.sleep(0.3)
    assert not opening.done()
    await desktop.send_json({'terminals': {'one': True}})
    assert await _echoes(await asyncio.wait_for(opening, 3))


@pytest.mark.asyncio
async def test_the_viewer_id_does_not_reach_ttyd(gateway):
    client, asked = gateway
    await client.ws_connect(TERMINAL + '?viewer=%s&fontSize=14' % DESKTOP)
    await client.ws_connect(TERMINAL + '?viewer=bad')
    await client.ws_connect(TERMINAL + '?arg=watch&arg=x')  # ttyd would pass it to the terminal's command
    assert asked == ['/s/7/ws?fontSize=14', '/s/7/ws', '/s/7/ws']


@pytest.mark.asyncio
async def test_unknown_sessions_are_left_out_and_a_bad_report_ends_the_socket(gateway):
    client, _ = gateway
    socket, first = await _viewer(client, DESKTOP, one=False, gone=True)
    assert first['terminals'] == {'one': 'free'}
    await socket.send_str('{"terminals": 1}')
    assert (await socket.receive(timeout=3)).data == aiohttp.WSCloseCode.POLICY_VIOLATION


@pytest.mark.asyncio
async def test_refused_requests(gateway, monkeypatch):
    client, _ = gateway
    assert (await client.get('/api/viewers?viewer=bad')).status == 400
    assert (await client.get('/api/viewers?viewer=' + DESKTOP)).status == 400  # not a websocket
    upgrade = {'Upgrade': 'websocket', 'Connection': 'Upgrade'}
    path = '/api/viewers?viewer=' + DESKTOP
    assert (await client.get(path, headers={**upgrade, 'Origin': 'https://evil.example.com'})).status == 403
    assert (await client.get(path, headers={**upgrade, 'Authorization': ''})).status == 401
    monkeypatch.setattr(server.terminal_viewers, 'MAX_VIEWERS', 0)
    assert (await client.get(path, headers=upgrade)).status == 503


@pytest.mark.asyncio
async def test_an_agent_on_the_unix_socket_is_refused(gateway):
    client, _ = gateway
    folder = tempfile.mkdtemp()  # short: a socket path has a length limit
    path = os.path.join(folder, 'c.sock')
    site = web.UnixSite(client.server.runner, path)
    old, client.app._state['socket'] = client.app['socket'], path
    try:
        await site.start()
        async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=path)) as agent:
            async with agent.get('http://localhost/api/viewers?viewer=' + DESKTOP) as response:
                assert response.status == 403
    finally:
        client.app._state['socket'] = old
        shutil.rmtree(folder)
