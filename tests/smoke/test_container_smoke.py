import asyncio
import importlib.util
from pathlib import Path

import aiohttp
import pytest

spec = importlib.util.spec_from_file_location('container_smoke', Path(__file__).with_name('container_smoke.py'))
container_smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(container_smoke)


class ClosingSocket:
    """A terminal websocket that sends OUTPUT and closes with CODE once something is typed."""
    def __init__(self, output, code):
        self.output, self.code = list(output), code
        self.close_code = None
        self.typed = asyncio.Event()

    def __aiter__(self):
        return self._messages()

    async def _messages(self):
        for data in self.output:
            yield aiohttp.WSMessage(aiohttp.WSMsgType.BINARY, b'0' + data, None)
        await self.typed.wait()
        self.close_code = self.code

    async def send_bytes(self, data):
        if self.close_code is not None:
            raise aiohttp.ClientConnectionResetError('Cannot write to closing transport')
        self.typed.set()


def test_a_terminal_that_closes_while_notes_are_awaited_fails_with_its_code_and_last_output():
    async def empty_notes(method, path, data=None):
        return {'content': ''}

    async def run():
        ws = ClosingSocket([b'starting\r\n', b'Bye from Zellij!\r\n'], 1006)
        terminal = container_smoke._Terminal(ws)
        await terminal.wait_for_output()
        await container_smoke._notes_after_typing(empty_notes, terminal, 'name')

    with pytest.raises(RuntimeError, match=r'(?s)Terminal closed \(code 1006\).*Bye from Zellij!'):
        asyncio.run(asyncio.wait_for(run(), 5))


def test_a_terminal_that_closes_before_any_output_says_so_with_its_code():
    async def run():
        ws = ClosingSocket([], 1000)
        ws.typed.set()
        await container_smoke._Terminal(ws).wait_for_output()

    with pytest.raises(RuntimeError, match=r'Terminal closed \(code 1000\)'):
        asyncio.run(asyncio.wait_for(run(), 5))


def test_the_last_output_is_shown_without_terminal_escapes():
    async def run():
        ws = ClosingSocket([b"\x1b[31m\xc3\x97\x1b[0m Thread '\x1b[0;31mscreen\x1b[0m' panicked.\r\n"
                            b'\x1b]8;;\x1b\\\x1b[?25h\x1b[36m  help:\x1b[m'], 1000)
        ws.typed.set()
        terminal = container_smoke._Terminal(ws)
        await asyncio.sleep(0)
        await terminal.wait_for_output()
        await asyncio.wait([terminal._reader])
        terminal.check_open()

    with pytest.raises(RuntimeError) as failure:
        asyncio.run(asyncio.wait_for(run(), 5))
    assert "× Thread 'screen' panicked." in str(failure.value)
    assert '\\x1b' not in str(failure.value)
