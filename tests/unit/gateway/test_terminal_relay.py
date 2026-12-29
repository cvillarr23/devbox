"""The terminal websocket relay: a browser that stops answering is cut off, so ttyd ends its zellij client."""
import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.gateway import server, viewers


async def _relay_pair(closed, env_type=None, terminal_ends=False, terminal=None):
    """A stand-in for ttyd that sets CLOSED when its websocket ends, and a gateway relaying to it."""
    async def ttyd(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        if terminal_ends:
            await ws.close()
        async for _ in ws:
            pass
        closed.set()
        return ws
    upstream_app = web.Application()
    upstream_app.router.add_get('/ws', ttyd)
    upstream = TestServer(upstream_app)
    await upstream.start_server()

    async def relay(request):
        return await server._relay_terminal(request, request.app['session'], str(upstream.make_url('/ws')), [], env_type, 'one', None)
    gateway_app = web.Application()
    gateway_app.router.add_get('/ws', relay)
    gateway_app['session'] = aiohttp.ClientSession()
    gateway_app['viewers'] = registry = viewers.TerminalViewers()
    gateway_app['runtime'] = SimpleNamespace(can_watch=lambda name: True)
    if terminal:
        registry.attach = lambda *args, **kwargs: terminal
    gateway = TestClient(TestServer(gateway_app))
    await gateway.start_server()
    return upstream, gateway


async def _close(upstream, gateway):
    await gateway.app['session'].close()
    await gateway.close()
    await upstream.close()


@pytest.mark.asyncio
async def test_a_browser_that_stops_answering_pings_closes_the_terminal(monkeypatch):
    monkeypatch.setattr(server, 'TERMINAL_HEARTBEAT', 0.2)
    closed = asyncio.Event()
    upstream, gateway = await _relay_pair(closed)
    try:
        # A sleeping phone: the socket stays open but nothing answers the gateway's pings.
        browser = await gateway.ws_connect('/ws', autoping=False)
        await asyncio.wait_for(closed.wait(), 3)
        await browser.close()
    finally:
        await _close(upstream, gateway)


@pytest.mark.asyncio
async def test_a_browser_that_answers_pings_stays_attached(monkeypatch):
    monkeypatch.setattr(server, 'TERMINAL_HEARTBEAT', 0.2)
    closed = asyncio.Event()
    upstream, gateway = await _relay_pair(closed)
    try:
        browser = await gateway.ws_connect('/ws')
        reader = asyncio.create_task(browser.receive())  # reading lets aiohttp answer each ping
        await asyncio.sleep(1)
        assert not closed.is_set()
        await browser.close()
        await asyncio.wait_for(closed.wait(), 3)
        reader.cancel()
    finally:
        await _close(upstream, gateway)


@pytest.mark.asyncio
async def test_a_relay_the_terminal_ends_counts_a_reconnect(monkeypatch):
    counted = []
    monkeypatch.setattr(server.stats, 'count', lambda name, value=1, **fields: counted.append((name, fields)))
    upstream, gateway = await _relay_pair(asyncio.Event(), 'ssh', terminal_ends=True)
    try:
        browser = await gateway.ws_connect('/ws')
        await asyncio.wait_for(browser.receive(), 3)
        await asyncio.sleep(0.1)
        assert counted == [('perf.ws_reconnect', {'env_type': 'ssh', 'side': 'server'})]
    finally:
        await _close(upstream, gateway)


@pytest.mark.asyncio
async def test_a_relay_the_browser_closes_counts_nothing(monkeypatch):
    counted = []
    monkeypatch.setattr(server.stats, 'count', lambda name, value=1, **fields: counted.append(name))
    closed = asyncio.Event()
    upstream, gateway = await _relay_pair(closed, 'local')
    try:
        browser = await gateway.ws_connect('/ws')
        await browser.close()
        await asyncio.wait_for(closed.wait(), 3)
        await asyncio.sleep(0.1)
        assert counted == []
    finally:
        await _close(upstream, gateway)


@pytest.mark.asyncio
async def test_an_evicted_terminal_closes_at_once_even_when_the_browser_is_suspended():
    closed, terminal = asyncio.Event(), viewers.Terminal('one', 'phone-001', 0)
    upstream, gateway = await _relay_pair(closed, terminal=terminal)
    try:
        browser = await gateway.ws_connect('/ws', autoping=False)  # it never reads, so it answers no close
        await asyncio.sleep(0.1)
        assert not closed.is_set()
        terminal.evicted.set()
        await asyncio.wait_for(closed.wait(), 2)
        message = await browser.receive()
        assert (message.type, message.data) == (aiohttp.WSMsgType.CLOSE, 1000)
    finally:
        await _close(upstream, gateway)
