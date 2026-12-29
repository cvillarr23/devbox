"""The loopback ports the gateway's ttyd terminals listen on.

Other programs share these ports, another gateway's ttyd among them, so a port is checked before it is
used and each ttyd serves under a base path only its own gateway knows.
"""
import asyncio
import contextlib
import secrets
import socket

import aiohttp

FIRST = 7690  # the browser's /s/<slot>/ is the session's port - FIRST
PORTS = range(FIRST, FIRST + 100)
RECORDED_PORT_SECONDS = 2


def new_base(port):
    """A base path for one ttyd on PORT that no other program can guess."""
    return '/s/%d-%s' % (port - FIRST, secrets.token_hex(8))


async def wait_free(port):
    """Give PORT a moment to become free: a session's previous ttyd may still be exiting, and moving off the
    port would change the session's address for nothing."""
    deadline = asyncio.get_running_loop().time() + RECORDED_PORT_SECONDS
    while taken(port) and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(.1)


def first_free(recorded, used):
    """RECORDED while it is free, else the lowest free port outside USED, the ports no other session may take."""
    wanted = [recorded] if recorded else []
    wanted += [port for port in PORTS if port not in used and port != recorded]
    port = next((port for port in wanted if not taken(port)), None)
    if port is None:
        raise ValueError(_none_free(recorded))
    return port


def _none_free(recorded):
    message = 'Session capacity reached: no free terminal port from %d to %d' % (PORTS[0], PORTS[-1])
    return message + (', and the recorded port %d is taken' % recorded if recorded else '')


def taken(port):
    """Whether another program has PORT."""
    return _accepts(port) or not _bindable(port)


def _accepts(port):
    """macOS lets a loopback bind sit beside a listener on every address, so _bindable alone misses that one."""
    with contextlib.suppress(OSError), socket.create_connection(('127.0.0.1', port), timeout=.2):
        return True
    return False


def _bindable(port):
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # as ttyd binds: TIME_WAIT is free
        try:
            probe.bind(('127.0.0.1', port))
        except OSError:
            return False
    return True


async def answers(port, base):
    """Whether the ttyd serving under BASE answers on PORT."""
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=1)) as client:
            async with client.get('http://127.0.0.1:%d%s/token' % (port, base), allow_redirects=False) as reply:
                return reply.status == 200
    except (aiohttp.ClientError, asyncio.TimeoutError):
        return False
