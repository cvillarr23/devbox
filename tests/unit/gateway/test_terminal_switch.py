"""A terminal's switch between the normal client and the read-only one, against a stand-in for ttyd."""
import asyncio
import json
from types import SimpleNamespace

import aiohttp
import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from devbox.gateway import server, terminal_relay, viewers, watch_pacer

NARROW, WIDE = (80, 24), (200, 50)


class Ttyd:
    """Every connection: its mode, its first message's size and what came after. `refuse` holds modes that end at once."""

    def __init__(self):
        self.connections, self.refuse, self.gate = [], set(), asyncio.Event()
        self.gate.set()

    async def serve(self, request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        mode = request.query.get('arg', 'attach')
        if mode in self.refuse:
            await ws.close()
            return ws
        hello = json.loads((await ws.receive()).data)
        connection = SimpleNamespace(mode=mode, ws=ws, size=(hello['columns'], hello['rows']), got=[], open=True)
        self.connections.append(connection)
        await self.gate.wait()
        await ws.send_bytes(b'1title')
        await ws.send_bytes(b'2{}')
        await ws.send_bytes(b'0' + mode.encode() + b' screen')
        async for message in ws:
            connection.got.append(message.data)
        connection.open = False
        return ws


class Page:
    def __init__(self, ws):
        self.ws = ws

    async def until(self, wanted):
        """The output up to and with WANTED."""
        seen = b''
        while wanted not in seen:
            message = await self.ws.receive(timeout=3)
            assert message.type == aiohttp.WSMsgType.BINARY, (message, seen)
            seen += message.data
        return seen

    async def type(self, *keys):
        for key in keys:
            await self.ws.send_bytes(b'0' + key)


@pytest_asyncio.fixture
async def setup(monkeypatch):
    monkeypatch.setattr(terminal_relay, 'PAINT_WAIT', 0.05)
    monkeypatch.setattr(terminal_relay, 'READY_WAIT', 0.1)
    ttyd, registry = Ttyd(), viewers.TerminalViewers()
    app = web.Application()
    app.router.add_get('/ws', ttyd.serve)
    upstream = TestServer(app)
    await upstream.start_server()

    async def relay(request):
        return await server._relay_terminal(request, request.app['client'], str(upstream.make_url('/ws')), [], 'local', 'one', None)
    gateway_app = web.Application()
    gateway_app.router.add_get('/ws', relay)
    gateway_app.update(client=aiohttp.ClientSession(), viewers=registry, runtime=SimpleNamespace(can_watch=lambda name: True))
    gateway = TestClient(TestServer(gateway_app))
    await gateway.start_server()
    other = registry.attach('one', None, True)
    registry.resized(other, WIDE)
    browser = await gateway.ws_connect('/ws')
    await browser.send_bytes(json.dumps({'columns': NARROW[0], 'rows': NARROW[1]}).encode())
    page = Page(browser)
    await page.until(b'attach screen')
    terminal = next(t for t in registry.terminals if t is not other)

    async def go_idle():
        terminal.used_at -= viewers.IDLE
        other.used_at += 1
        registry.sweep()
    yield SimpleNamespace(ttyd=ttyd, registry=registry, page=page, terminal=terminal, other=other, go_idle=go_idle)
    ttyd.gate.set()
    await browser.close()
    await gateway.app['client'].close()
    await gateway.close()
    await upstream.close()


async def _eventually(check):
    for _ in range(150):
        if check():
            return
        await asyncio.sleep(0.02)
    assert check()


@pytest.mark.asyncio
async def test_an_idle_terminal_is_shown_read_only_at_the_others_size(setup):
    await setup.go_idle()
    seen = await setup.page.until(b'watch screen')
    assert b'0\x1bc\x1b]7075;view-only;200;50\x07' in seen and b'title' not in seen.split(b'\x1bc')[1]
    attach, watch = setup.ttyd.connections
    assert (watch.mode, watch.size) == ('watch', WIDE)
    await _eventually(lambda: not attach.open)  # so it no longer sets the size
    await watch.ws.send_bytes(b'0live output')
    await setup.page.until(b'live output')
    setup.registry.resized(setup.other, (120, 40))
    await setup.page.until(b'view-only;120;40')
    await _eventually(lambda: watch.got == [b'1{"columns": 120, "rows": 40}'])


@pytest.mark.asyncio
async def test_what_is_typed_while_it_wakes_arrives_in_order(setup):
    await setup.go_idle()
    await setup.page.until(b'watch screen')
    setup.ttyd.gate.clear()
    await setup.page.type(b'\x1b', b'\x1b[I', b'a', b'\x1b[<0;5;5M')
    await _eventually(lambda: len(setup.ttyd.connections) == 3)
    await setup.page.type(b'b', b'c')
    await asyncio.sleep(0.1)
    setup.ttyd.gate.set()
    await setup.page.until(b'attach screen')
    await setup.page.type(b'd')
    _, watch, attach = setup.ttyd.connections
    await _eventually(lambda: len(attach.got) == 5)
    assert attach.got == [b'0\x1b', b'0a', b'0b', b'0c', b'0d'] and attach.size == NARROW
    assert watch.got == []  # Esc would end it


@pytest.mark.asyncio
async def test_a_tap_wakes_it_and_is_not_sent(setup):
    await setup.go_idle()
    await setup.page.until(b'watch screen')
    await setup.page.type(b'\x1b]7075;wake\x07')
    seen = await setup.page.until(b'attach screen')
    assert b'\x1b]7075;live\x07' in seen
    await setup.page.type(b'\x1b]7075;wake\x07', b'x')  # one that comes late is not sent either
    await _eventually(lambda: setup.ttyd.connections[2].got == [b'0x'])


@pytest.mark.asyncio
async def test_focus_and_mouse_movement_do_not_wake_it(setup):
    await setup.go_idle()
    await setup.page.until(b'watch screen')
    await setup.page.type(b'\x1b[I', b'\x1b[<35;5;5M', b'\x1b[O')
    await asyncio.sleep(0.2)
    assert len(setup.ttyd.connections) == 2 and setup.ttyd.connections[1].got == []


@pytest.mark.asyncio
async def test_the_size_a_view_only_page_draws_is_not_taken_for_its_own(setup):
    await setup.go_idle()
    await setup.page.until(b'watch screen')
    await setup.page.ws.send_bytes(b'1{"columns": 200, "rows": 50}')
    await setup.page.type(b'a')
    await setup.page.until(b'attach screen')
    assert setup.ttyd.connections[2].size == NARROW and setup.ttyd.connections[1].got == []


@pytest.mark.asyncio
async def test_without_a_working_read_only_client_the_terminal_stays_as_it_was(setup):
    setup.ttyd.refuse.add('watch')
    await setup.go_idle()
    await _eventually(lambda: not setup.terminal.can_watch)
    await setup.page.type(b'a')
    await _eventually(lambda: setup.ttyd.connections[0].got == [b'0a'])
    assert len(setup.ttyd.connections) == 1 and setup.terminal.view is None


@pytest.mark.asyncio
async def test_a_failed_wake_makes_the_page_connect_again(setup):
    await setup.go_idle()
    await setup.page.until(b'watch screen')
    setup.ttyd.refuse.add('attach')
    await setup.page.type(b'a')
    message = await setup.page.ws.receive(timeout=3)
    assert (message.type, message.data) == (aiohttp.WSMsgType.CLOSE, 1012)


@pytest.mark.asyncio
async def test_a_session_that_ends_while_watched_is_not_opened_again(setup):
    await setup.go_idle()
    await setup.page.until(b'watch screen')
    await setup.ttyd.connections[1].ws.close()
    message = await setup.page.ws.receive(timeout=3)
    assert (message.type, message.data) == (aiohttp.WSMsgType.CLOSE, 1000)
    assert len(setup.ttyd.connections) == 2


@pytest.mark.asyncio
async def test_a_key_during_the_switch_to_read_only_calls_it_off(setup):
    setup.ttyd.gate.clear()
    await setup.go_idle()
    await _eventually(lambda: len(setup.ttyd.connections) == 2)
    await setup.page.type(b'a')
    await _eventually(lambda: setup.ttyd.connections[0].got == [b'0a'])
    setup.ttyd.gate.set()
    await _eventually(lambda: not setup.ttyd.connections[1].open)
    assert setup.ttyd.connections[0].open


@pytest.mark.asyncio
async def test_the_screen_waits_until_the_page_has_its_size(setup, monkeypatch):
    monkeypatch.setattr(terminal_relay, 'READY_WAIT', 30)
    await setup.go_idle()
    await setup.page.until(b'view-only;200;50')
    await setup.ttyd.connections[1].ws.send_bytes(b'0later')
    with pytest.raises(asyncio.TimeoutError):
        await setup.page.ws.receive(timeout=0.3)
    await setup.page.type(b'\x1b]7075;ready\x07')
    seen = await setup.page.until(b'later')
    assert seen.index(b'watch screen') < seen.index(b'later')
    assert setup.ttyd.connections[1].got == [] and setup.terminal.view


def _drawing(text):
    """One whole screen of two rows, as the watcher sends it."""
    return b'\x1bP=1s\x1b\x1b[1;1H%s\x1b[2;1H%s\x1bP=2s\x1b' % (text, text)


async def _watched(setup):
    """The watcher's connection, once the page shows it."""
    await setup.go_idle()
    await setup.page.until(b'watch screen')
    return setup.ttyd.connections[1]


async def _draw(watch, *texts):
    for text in texts:
        await watch.ws.send_bytes(b'0' + _drawing(text))


@pytest.mark.asyncio
async def test_a_view_only_terminal_gets_the_newest_screen_once_in_a_while(setup, monkeypatch):
    monkeypatch.setattr(watch_pacer, 'INTERVAL', 0.3)
    watch = await _watched(setup)
    await _draw(watch, b'one')
    assert b'one' in await setup.page.until(b'one')
    await _draw(watch, b'two', b'three')
    seen = await setup.page.until(b'three')
    assert b'two' not in seen and b'P=1s' not in seen


@pytest.mark.asyncio
async def test_waking_does_not_wait_for_the_held_screen(setup, monkeypatch):
    monkeypatch.setattr(watch_pacer, 'INTERVAL', 30)
    watch = await _watched(setup)
    await _draw(watch, b'one')
    await setup.page.until(b'one')
    await _draw(watch, b'two')
    await asyncio.sleep(0.1)
    await setup.page.type(b'a')
    assert b'two' not in await setup.page.until(b'attach screen')  # the newest screen, not the held one
    await setup.ttyd.connections[2].ws.send_bytes(b'0' + _drawing(b'live'))
    assert b'P=1s' in await setup.page.until(b'live')  # the normal client's output is left as it is


@pytest.mark.asyncio
async def test_a_resize_passes_the_held_screen_and_draws_at_once(setup, monkeypatch):
    monkeypatch.setattr(watch_pacer, 'INTERVAL', 30)
    watch = await _watched(setup)
    await _draw(watch, b'one')
    await setup.page.until(b'one')
    await _draw(watch, b'two')
    await asyncio.sleep(0.1)
    setup.registry.resized(setup.other, (120, 40))
    seen = await setup.page.until(b'view-only;120;40')
    assert seen.index(b'two') < seen.index(b'view-only')
    await _eventually(lambda: watch.got)
    await _draw(watch, b'three')
    await setup.page.until(b'three')


@pytest.mark.asyncio
async def test_the_last_screen_of_an_ended_session_is_not_held_back(setup, monkeypatch):
    monkeypatch.setattr(watch_pacer, 'INTERVAL', 30)
    watch = await _watched(setup)
    await _draw(watch, b'one', b'last')
    await watch.ws.close()
    await setup.page.until(b'last')



@pytest.mark.asyncio
async def test_the_last_screen_is_sent_once_the_output_stops(setup, monkeypatch):
    monkeypatch.setattr(watch_pacer, 'INTERVAL', 0.3)
    watch = await _watched(setup)
    for burst in ([b'a', b'b', b'c'], [b'd', b'e']):
        await _draw(watch, *burst)
        await setup.page.until(burst[-1] + b'\x1b[2;1H')  # nothing more comes from the watcher


def _paced_senders():
    return [task for task in asyncio.all_tasks() if task.get_coro().__name__ == '_send_paced']


@pytest.mark.asyncio
async def test_closing_the_page_cancels_the_wait_for_the_held_screen(setup, monkeypatch):
    monkeypatch.setattr(watch_pacer, 'INTERVAL', 30)
    watch = await _watched(setup)
    await _draw(watch, b'one')
    await setup.page.until(b'one')
    await _draw(watch, b'two')
    await asyncio.sleep(0.1)
    assert _paced_senders()
    await setup.page.ws.close()
    await _eventually(lambda: not _paced_senders())
