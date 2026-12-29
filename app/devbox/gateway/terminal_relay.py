"""One browser terminal's connection to ttyd, which can change between the normal client and a read-only one.

Zellij sizes a session to its smallest client, except for `zellij watch`. While the viewers' registry says that
a terminal is view-only, the relay shows it through ttyd's `?arg=watch`. The browser's websocket stays open
through every switch, so the page keeps its focus and typed keys can wait for the normal client.

A watcher draws the whole screen for every change, so its output is paced (`watch_pacer`).

ttyd's protocol is in docs/api.md, "Terminal websocket".
"""
import asyncio
import contextlib
import json

import aiohttp

from devbox.gateway.terminal_input import FROM_PAGE, READY, sort_input
from devbox.gateway.watch_pacer import WatchPacer

MAX_MESSAGE = 16 * 1024 * 1024
MAX_HELD = 64 * 1024   # bytes typed while the normal client connects; more is dropped
SWITCH_TIMEOUT = 20    # seconds a new connection may take to show something
PAINTED = 400          # bytes of output that are more than a client's setup sequences
READY_WAIT = 1         # seconds the page gets to take its new size; an older client never says that it has
PAINT_WAIT = 1         # seconds to wait for that many once the first output came

INPUT, RESIZE, OUTPUT = b'0', b'1', b'0'
RECONNECT = 1012   # a close code after which a terminal client connects again; after 1000 it waits for the user
RESET = b'\x1bc'
# Private sequences that tell the page how to draw the terminal. A client that doesn't know them ignores them.
LIVE = b'\x1b]7075;live\x07'
VIEW_ONLY = b'\x1b]7075;view-only;%d;%d\x07'


class SwitchFailed(Exception):
    pass


def _size_of(payload):
    """(columns, rows) in a ttyd JSON message, or None."""
    try:
        message = json.loads(payload)
        size = message['columns'], message['rows']
    except (ValueError, TypeError, KeyError):
        return None
    return size if all(isinstance(n, int) and 0 < n < 10000 for n in size) else None


def _resize_message(size):
    return RESIZE + json.dumps({'columns': size[0], 'rows': size[1]}).encode()


class TerminalRelay:
    def __init__(self, client, url, protocols, registry, terminal):
        self.client, self.url, self.protocols = client, url, protocols
        self.registry, self.terminal = registry, terminal
        self.browser = None
        self.upstream = None
        self.hello = None      # the client's first message: ttyd's token and the size
        self.shown = None      # None while live, else the (columns, rows) the watcher is drawn at
        self.pacer = None      # holds back the watcher's output; None while live
        self.pending = asyncio.Event()  # the pacer got output
        self.holding = False   # keys wait in `held` for the normal client
        self.held = []
        self.page_ready = asyncio.Event()
        self.drawn = asyncio.Event()  # the page has the first screen of `upstream`, so the rest may follow
        self.ended_by_terminal = False
        self.close_code = aiohttp.WSCloseCode.OK

    async def connect(self):
        self.upstream = await self._connect(watching=False)

    async def run(self, browser):
        """Relay until either side ends or the terminal is evicted."""
        self.browser = browser
        tasks = [asyncio.create_task(work) for work in (
            self._from_terminal(), self._from_browser(), self._follow_registry(), self.terminal.evicted.wait(),
            self._send_paced())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            self.ended_by_terminal = tasks[0].done() and not tasks[1].done()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def close(self):
        if self.upstream:
            await self.upstream.close()

    async def _connect(self, watching):
        url = self.url + ('&' if '?' in self.url else '?') + 'arg=watch' if watching else self.url
        return await self.client.ws_connect(url, protocols=self.protocols, max_msg_size=MAX_MESSAGE)

    # --- the browser's messages --------------------------------------------

    async def _from_browser(self):
        async for message in self.browser:
            if message.type not in (aiohttp.WSMsgType.TEXT, aiohttp.WSMsgType.BINARY):
                break
            data = message.data.encode() if message.type == aiohttp.WSMsgType.TEXT else message.data
            if self.hello is None:
                await self._note_hello(data)
            elif data[:1] == INPUT:
                if not self._note_input(data[1:]):
                    continue
            elif data[:1] == RESIZE and not self._note_resize(data[1:]):
                continue
            await self._forward(message)

    async def _forward(self, message):
        with contextlib.suppress(ConnectionError):  # an ended terminal is noticed by its reader
            if message.type == aiohttp.WSMsgType.TEXT:
                await self.upstream.send_str(message.data)
            else:
                await self.upstream.send_bytes(message.data)

    async def _note_hello(self, data):
        """A page that connects again may still draw the size of its view-only time, so it is told that it is live."""
        self.hello = data
        if _size_of(data):
            self._note_size(data)
            await self.browser.send_bytes(OUTPUT + LIVE)

    def _note_size(self, payload):
        size = _size_of(payload)
        if size:
            self.registry.resized(self.terminal, size)

    def _note_resize(self, payload):
        """Whether the terminal gets this resize. A view-only page reports the size it draws, not its own."""
        if self.shown:
            return False
        self._note_size(payload)
        return True

    def _note_input(self, data):
        """Whether the terminal gets this input now. A watcher gets none: Esc would end it. What was typed is held,
        but not a click, whose position would be wrong at the size the terminal gets back."""
        if data == READY:
            self.page_ready.set()
            return False
        keys, mouse = sort_input(data)
        if self.shown or self.holding:
            self._hold(keys)
        if keys or mouse:
            self.registry.used(self.terminal)
        return not (self.shown or self.holding or data.startswith(FROM_PAGE))

    def _hold(self, keys):
        if keys and sum(map(len, self.held)) + len(keys) <= MAX_HELD:
            self.held.append(keys)

    # --- the terminal's output ---------------------------------------------

    async def _from_terminal(self):
        while True:
            upstream = self.upstream
            async for message in upstream:
                if upstream is not self.upstream or message.type not in (aiohttp.WSMsgType.TEXT, aiohttp.WSMsgType.BINARY):
                    break
                await self._pass_on(message)
            if upstream is self.upstream:
                await self._send_output(self.pacer.drain() if self.pacer else b'')
                return
            await self.drawn.wait()

    async def _pass_on(self, message):
        data = message.data.encode() if message.type == aiohttp.WSMsgType.TEXT else message.data
        if self.pacer and data[:1] == OUTPUT:
            self.pacer.feed(data[1:])
            self.pending.set()
        elif message.type == aiohttp.WSMsgType.TEXT:
            await self.browser.send_str(message.data)
        else:
            await self.browser.send_bytes(message.data)

    async def _send_paced(self):
        """Send what the pacer holds when it is due. The watcher is read all along, so a slow browser gets the
        newest screen instead of a backlog."""
        while True:
            self.pending.clear()
            delay = self.pacer.delay() if self.pacer else None
            if delay == 0:
                await self._send_output(self.pacer.take())
                continue
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.pending.wait(), delay)

    async def _send_output(self, data):
        if data:
            await self.browser.send_bytes(OUTPUT + data)

    # --- switching ---------------------------------------------------------

    async def _follow_registry(self):
        """Returns only when a switch back to the normal client failed; the page then connects again."""
        while True:
            await self.terminal.changed.wait()
            self.terminal.changed.clear()
            try:
                await self._apply(self.terminal.view)
            except (SwitchFailed, aiohttp.ClientError, asyncio.TimeoutError, OSError):
                if self.shown:
                    self.close_code = RECONNECT
                    return
                self.registry.cannot_watch(self.terminal)

    async def _apply(self, view):
        if self.hello is None or not _size_of(self.hello) or view == self.shown:
            return
        if view and self.shown:
            await self._resize_watcher(view)
        else:
            await self._switch(view)

    async def _resize_watcher(self, view):
        """The page first: the watcher draws its screen again when it is resized."""
        await self._send_output(self.pacer.take())  # drawn for the old size
        self.shown = view
        await self._tell_page(VIEW_ONLY % view)
        self.pacer.hurry()
        await self.upstream.send_bytes(_resize_message(view))

    async def _switch(self, view):
        """Show the terminal through a new connection. The old one goes on until the new one has drawn the screen."""
        upstream = await self._connect(watching=bool(view))
        try:
            await upstream.send_bytes(self._hello_at(view or self.terminal.size))
            screen = await asyncio.wait_for(self._first_screen(upstream), SWITCH_TIMEOUT)
            if bool(self.terminal.view) != bool(view):  # used, or idle again, meanwhile
                self.terminal.changed.set()
                await upstream.close()
                return
        except BaseException:
            await upstream.close()
            raise
        self.drawn.clear()
        pacer, screen = self._paced(view, screen)
        old, self.upstream, self.pacer = self.upstream, upstream, pacer
        self.holding, self.shown = not view, view
        # Closing the old one also ends the read in _from_terminal, which goes on with the new one.
        await asyncio.gather(old.close(), self._draw(RESET + (VIEW_ONLY % view if view else LIVE), screen), self._send_held())

    @staticmethod
    def _paced(view, screen):
        """(the pacer for a connection in mode VIEW, what of its first SCREEN to draw now)."""
        if not view:
            return None, screen
        pacer = WatchPacer()
        pacer.feed(screen)
        return pacer, pacer.take()

    async def _draw(self, mode, screen):
        await self._tell_page(mode)
        await self.browser.send_bytes(OUTPUT + screen)
        self.drawn.set()

    async def _tell_page(self, mode):
        """Send MODE and wait until the page has its size: a screen drawn on a grid of another size is garbled."""
        self.page_ready.clear()
        await self.browser.send_bytes(OUTPUT + mode)
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self.page_ready.wait(), READY_WAIT)

    def _hello_at(self, size):
        hello = json.loads(self.hello)
        if size:
            hello.update(columns=size[0], rows=size[1])
        return json.dumps(hello).encode()

    async def _first_screen(self, upstream):
        """The first output of a new connection. Its title and options are left out: the page has them."""
        screen, enough_at = b'', None
        clock = asyncio.get_running_loop().time
        while len(screen) < PAINTED:
            try:
                message = await upstream.receive(None if enough_at is None else max(0.01, enough_at - clock()))
            except asyncio.TimeoutError:
                break
            if message.type not in (aiohttp.WSMsgType.TEXT, aiohttp.WSMsgType.BINARY):
                raise SwitchFailed('the terminal ended before it showed anything')
            data = message.data.encode() if message.type == aiohttp.WSMsgType.TEXT else message.data
            if data[:1] == OUTPUT:
                screen += data[1:]
                enough_at = enough_at or clock() + PAINT_WAIT
        return screen

    async def _send_held(self):
        while self.holding and self.held:
            await self.upstream.send_bytes(INPUT + self.held.pop(0))
        self.holding = False
