"""Read-only terminal listeners for the PM workspace.

A Zellij session is sized to its smallest attached client, so a small inline view would shrink the
child's layout for anyone in its full terminal. Zellij 0.41 has no watch-only attach, so the two never
run together: a listener is refused while the full terminal has a viewer (`Runtime.viewers`), and
the server closes it the moment one connects. The full terminal then regains its size.

A PM page shows the selected child's terminal without letting a keystroke reach it. That view is a
second ttyd for the child, started on demand and without `-W` (ttyd 1.7 is read-only unless told
otherwise). The page renews it every few seconds; one that nobody renews is stopped.
"""
import asyncio
import contextlib
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PORT_START = 7790   # after the writable terminals' 7690-7789
SLOTS = 100
IDLE = 30           # seconds without a renewal before the listener is stopped


def ttyd_client_options():
    """ttyd client options for every terminal page (ttyd's own and driftty).

    No "leave site?" prompt: the session lives on in Zellij, so closing the tab loses nothing."""
    return ['-t', 'disableLeaveAlert=true']


def command(name, port):
    """The listener's command line. Never writable: no `-W` (ttyd 1.7 ignores input without it)."""
    return [os.environ.get('DEVBOX_TTYD', 'ttyd'), '-i', '127.0.0.1', '-p', str(port),
            '-b', f'/ro/{port - PORT_START}', *ttyd_client_options(), sys.executable, str(ROOT / 'terminal.py'), name]


class Peeks:
    def __init__(self):
        self.listeners = {}  # session -> {'port', 'proc', 'seen'}
        self.lock = asyncio.Lock()

    async def open(self, name):
        """Start (or renew) NAME's read-only listener; returns its slot for /ro/<slot>/."""
        async with self.lock:
            item = self.listeners.get(name)
            if item and item['proc'].returncode is None:
                item['seen'] = time.monotonic()
                return item['port'] - PORT_START
            used = {i['port'] for i in self.listeners.values() if i['proc'].returncode is None}
            port = next((p for p in range(PORT_START, PORT_START + SLOTS) if p not in used), None)
            if port is None:
                raise ValueError('Too many read-only terminals open')
            proc = await asyncio.create_subprocess_exec(*command(name, port), stdout=asyncio.subprocess.DEVNULL)
            try:
                for _ in range(50):
                    if proc.returncode is not None:
                        raise RuntimeError('Read-only terminal failed to start')
                    try:
                        _, writer = await asyncio.open_connection('127.0.0.1', port)
                        writer.close()
                        await writer.wait_closed()
                        break
                    except OSError:
                        await asyncio.sleep(.1)
                else:
                    raise RuntimeError('Read-only terminal startup timed out')
            except BaseException:
                await _stop(proc)
                raise
            self.listeners[name] = {'port': port, 'proc': proc, 'seen': time.monotonic()}
            return port - PORT_START

    def port(self, slot):
        """The loopback port of an open listener in SLOT, else None."""
        for item in self.listeners.values():
            if item['port'] - PORT_START == slot and item['proc'].returncode is None:
                return item['port']
        return None

    async def close(self, name):
        item = self.listeners.pop(name, None)
        if item:
            await _stop(item['proc'])

    async def reap(self):
        """Stop listeners nobody renewed lately, and forget the ones that exited."""
        now = time.monotonic()
        for name, item in list(self.listeners.items()):
            if item['proc'].returncode is not None or now - item['seen'] > IDLE:
                await self.close(name)

    async def close_all(self):
        for name in list(self.listeners):
            await self.close(name)


async def _stop(proc):
    if proc.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), 5)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
