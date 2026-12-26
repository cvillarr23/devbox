"""Previews of the ports a session listens on, each proxied on a gateway port of its own.

A previewed server runs whatever an agent wrote, so it never shares the dashboard's origin: a port
is a separate origin, which can't read the API's answers or pass its Origin check. Cookies ignore
ports, so the browser's devbox cookie authenticates a preview, and is removed before forwarding.
"""
import asyncio
import contextlib
import ipaddress
import secrets
import time
from urllib.parse import urlsplit

import aiohttp
from aiohttp import web
from multidict import CIMultiDict

from devbox.store import devbox_store as store

# Headers that describe one hop, not the request or answer they came with.
_HOP = frozenset(('connection', 'keep-alive', 'proxy-authenticate', 'proxy-authorization', 'proxy-connection', 'te',
                  'trailer', 'transfer-encoding', 'upgrade'))
_HANDSHAKE = ('sec-websocket-key', 'sec-websocket-version', 'sec-websocket-protocol', 'sec-websocket-extensions')
# aiohttp would add these itself; the previewed server should see only what the browser sent.
_NOT_ADDED = ('Accept', 'Accept-Encoding', 'User-Agent')
_MAX_MESSAGE = 16 * 1024 * 1024
_CLOSE_SECONDS = 1


class Unavailable(Exception):
    """Why a preview can't be opened now."""


class _Gone(Exception):
    """The previewed server stopped, or its session ended, while a request was on its way."""


def _gone():
    return web.Response(status=404, text='The session no longer listens on this port.')


def local_host(addresses):
    """The loopback address that reaches a local server bound to ADDRESSES."""
    reached = sorted((_reached(a) for a in addresses), key=lambda a: (':' in a, a))
    return reached[0]


def _reached(address):
    ip = ipaddress.ip_address(address)
    mapped = getattr(ip, 'ipv4_mapped', None)
    ip = mapped or ip
    if ip.is_unspecified:
        return '127.0.0.1' if ip.version == 4 else '::1'
    return str(ip)


def forwardable(addresses):
    """Whether a remote target's forward, which connects to 127.0.0.1, reaches a server bound to ADDRESSES."""
    return any(a == '::' or _reached(a) == '127.0.0.1' for a in addresses)


def scope(address):
    """`all` for a server that other machines can reach directly, else `loopback`."""
    ip = ipaddress.ip_address(address)
    return 'all' if (getattr(ip, 'ipv4_mapped', None) or ip).is_unspecified else 'loopback'


class _Slot:
    """What one preview port shows: a port of one session, bound by uid so a new session of the same name
    inherits nothing."""

    def __init__(self):
        self.name = self.uid = self.port = None
        self.used = 0.0

    def assign(self, name, uid, port):
        self.name, self.uid, self.port = name, uid, port


class Previews:
    def __init__(self, runtime, token, cookie, slots, bind_host, auth):
        """TOKEN is a callable, so a rotated token counts at once."""
        self.runtime, self.token, self.cookie = runtime, token, cookie
        self.slots, self.bind_host, self.auth = list(slots), bind_host, auth
        self._listening = {}  # slot port -> (_Slot, AppRunner)
        self._lock = asyncio.Lock()
        self._client = None

    def off_reason(self):
        """Why no preview can be opened on this gateway, or ''."""
        if self.auth != 'token':
            return 'Previews need the access token sign-in: preview ports would bypass the front door'
        if not self.slots:
            return 'No preview ports are set (DEVBOX_PREVIEW_PORTS)'
        return ''

    async def owned(self, name, port):
        """The addresses NAME's processes listen on PORT at; empty when it owns no such port."""
        if name not in self.runtime.sessions:
            return []
        found = await self.runtime.listening(name)
        return [entry['address'] for entry in found or () if entry['port'] == port]

    def refusal(self, name, addresses):
        """Why a port bound to ADDRESSES can't be previewed, or ''."""
        if self.off_reason():
            return self.off_reason()
        if self.runtime.sessions[name]['target']['type'] != 'local' and not forwardable(addresses):
            return 'The forward to a remote target reaches only 127.0.0.1'
        return ''

    async def open(self, name, port):
        """The gateway port that shows NAME's PORT, starting its listener if needed."""
        uid = store.ensure_uid(name, create=True)
        async with self._lock:
            number, slot = self._assigned(uid, port) or await self._free_slot()
            slot.assign(name, uid, port)
            slot.used = time.monotonic()
            return number

    def _assigned(self, uid, port):
        return next(((number, slot) for number, (slot, _) in self._listening.items()
                     if (slot.uid, slot.port) == (uid, port)), None)

    async def _free_slot(self):
        """A port never used, else the least recently used one whose server is gone."""
        for number in self.slots:
            if number not in self._listening and await self._listen(number):
                return number, self._listening[number][0]
        for number, (slot, _) in sorted(self._listening.items(), key=lambda item: item[1][0].used):
            if not await self._alive(slot):
                return number, slot
        raise Unavailable('Every preview port is in use; close a server or widen DEVBOX_PREVIEW_PORTS')

    async def _listen(self, number):
        """Start the listener on NUMBER; False when another program holds it."""
        slot = _Slot()
        async def serve(request):
            return await self._serve(request, slot)

        app = web.Application()
        app.router.add_route('*', '/{path:.*}', serve)
        runner = web.AppRunner(app, access_log=None, handler_cancellation=True, shutdown_timeout=_CLOSE_SECONDS)
        await runner.setup()
        try:
            await web.TCPSite(runner, self.bind_host, number).start()
        except OSError:
            await runner.cleanup()
            return False
        self._listening[number] = slot, runner
        return True

    async def _alive(self, slot):
        """Whether SLOT's session still exists and still listens on its port."""
        if slot.name not in self.runtime.sessions or store.read_meta(slot.name).get('uid') != slot.uid:
            return False
        return bool(await self.owned(slot.name, slot.port))

    async def close(self):
        for _, runner in self._listening.values():
            await runner.cleanup()
        self._listening.clear()
        if self._client:
            await self._client.close()

    # --- one request ---------------------------------------------------------------

    async def _serve(self, request, slot):
        if not self._signed_in(request):
            return web.Response(status=401, text='Sign in to devbox, then open this preview again.')
        origin = request.headers.get('Origin')
        if origin and urlsplit(origin).netloc != request.host:
            return web.Response(status=403, text='Cross-origin requests are not allowed')
        if not await self._alive(slot):
            return _gone()
        try:
            return await self._forward(request, slot.name, slot.port)
        except _Gone:
            return _gone()
        except (aiohttp.ClientError, OSError, ValueError, asyncio.TimeoutError) as exc:
            return web.Response(status=502, text='The previewed server did not answer: %s' % exc)

    def _signed_in(self, request):
        token = self.token()
        if not token:
            return False
        bearer = ('Bearer ' + token).encode()
        cookie = request.cookies.get(self.cookie, '').encode()
        return secrets.compare_digest(cookie, token.encode()) or any(
            secrets.compare_digest(value.encode(), bearer) for value in request.headers.getall('Authorization', ()))

    async def _forward(self, request, name, port):
        url, authority = await self._upstream(name, port)
        url += request.raw_path
        headers = self._request_headers(request, authority)
        if self._client is None:
            # No cookie jar: one preview's cookies must never be replayed to another.
            self._client = aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(), auto_decompress=False,
                                                 timeout=aiohttp.ClientTimeout(total=None, sock_connect=10))
        if request.headers.get('Upgrade', '').lower() == 'websocket':
            return await self._relay_websocket(request, url, headers)
        async with self._client.request(request.method, url, headers=headers, allow_redirects=False,
                                        skip_auto_headers=_NOT_ADDED,
                                        data=request.content if request.body_exists else None) as upstream:
            return await self._stream_back(request, upstream, authority)

    async def _upstream(self, name, port):
        """(base URL to connect to, the host:port the previewed server knows itself by)."""
        addresses = await self.owned(name, port)
        if not addresses:
            raise _Gone
        if self.runtime.sessions[name]['target']['type'] != 'local':
            reached = await self.runtime.loopback_port(name, port)
            return f'http://127.0.0.1:{reached}', f'127.0.0.1:{port}'
        host = local_host(addresses)
        authority = f'[{host}]:{port}' if ':' in host else f'{host}:{port}'
        return 'http://' + authority, authority

    def _request_headers(self, request, authority):
        """The browser's headers without the devbox credentials, addressed to the previewed server, whose own
        Host and Origin checks would refuse the preview's address."""
        headers = CIMultiDict((k, v) for k, v in request.headers.items()
                              if k.lower() not in _HOP and k.lower() not in ('host', 'cookie'))
        headers['Host'] = authority
        if 'Origin' in headers:
            headers['Origin'] = 'http://' + authority
        self._drop_token_authorization(headers)
        cookies = [part.strip() for part in request.headers.get('Cookie', '').split(';')]
        kept = '; '.join(part for part in cookies if part and part.partition('=')[0].strip() != self.cookie)
        if kept:
            headers['Cookie'] = kept
        return headers

    def _drop_token_authorization(self, headers):
        """Every Authorization value holding the token goes, in whatever form; the app's own ones stay."""
        theirs = [value for value in headers.popall('Authorization', ()) if self.token() not in value]
        for value in theirs:
            headers.add('Authorization', value)

    def _response_headers(self, upstream, authority):
        headers = CIMultiDict()
        for key, value in upstream.headers.items():
            # Clear-Site-Data clears cookies for every port of the host, the devbox sign-in included.
            if key.lower() in _HOP or key.lower() == 'clear-site-data':
                continue
            if key.lower() == 'set-cookie' and value.partition('=')[0].strip() == self.cookie:
                continue  # it would sign the user out, or worse
            headers.add(key, _own_location(value, authority) if key.lower() == 'location' else value)
        return headers

    async def _stream_back(self, request, upstream, authority):
        response = web.StreamResponse(status=upstream.status, reason=upstream.reason,
                                      headers=self._response_headers(upstream, authority))
        await response.prepare(request)
        # A failure from here on can't become another answer: the connection just ends.
        with contextlib.suppress(aiohttp.ClientError, ConnectionError, asyncio.TimeoutError):
            async for chunk in upstream.content.iter_any():
                await response.write(chunk)
            await response.write_eof()
        return response

    async def _relay_websocket(self, request, url, headers):
        for name in _HANDSHAKE:
            headers.pop(name, None)
        protocols = [p.strip() for p in request.headers.get('Sec-WebSocket-Protocol', '').split(',') if p.strip()]
        async with self._client.ws_connect(url, protocols=protocols, headers=headers,
                                           max_msg_size=_MAX_MESSAGE) as upstream:
            downstream = web.WebSocketResponse(protocols=[upstream.protocol] if upstream.protocol else [],
                                               max_msg_size=_MAX_MESSAGE)
            await downstream.prepare(request)
            tasks = [asyncio.create_task(_pass_on(upstream, downstream)),
                     asyncio.create_task(_pass_on(downstream, upstream))]
            try:
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
            await upstream.close()
            await downstream.close()
            return downstream


async def _pass_on(source, dest):
    async for message in source:
        if message.type == aiohttp.WSMsgType.TEXT:
            await dest.send_str(message.data)
        elif message.type == aiohttp.WSMsgType.BINARY:
            await dest.send_bytes(message.data)
        else:
            break


def _own_location(value, authority):
    """A redirect to the previewed server's own loopback address, as a path on the preview."""
    target = urlsplit(value)
    try:
        ours = target.port == int(authority.rpartition(':')[2])
    except ValueError:
        return value
    if not ours or target.hostname not in ('localhost', '127.0.0.1', '::1', '0.0.0.0'):
        return value
    return (target.path or '/') + ('?' + target.query if target.query else '') + ('#' + target.fragment if target.fragment else '')
