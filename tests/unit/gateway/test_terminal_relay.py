"""The terminal websocket relay: a browser that stops answering is cut off, so ttyd ends its zellij client."""
import asyncio
import sys
from pathlib import Path

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.gateway import server


async def _relay_pair(closed):
    """A stand-in for ttyd that sets CLOSED when its websocket ends, and a gateway relaying to it."""
    async def terminal(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        async for _ in ws:
            pass
        closed.set()
        return ws
    upstream_app = web.Application()
    upstream_app.router.add_get('/ws', terminal)
    upstream = TestServer(upstream_app)
    await upstream.start_server()

    async def relay(request):
        return await server._relay_websocket(request, request.app['session'], str(upstream.make_url('/ws')), [])
    gateway_app = web.Application()
    gateway_app.router.add_get('/ws', relay)
    gateway_app['session'] = aiohttp.ClientSession()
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
