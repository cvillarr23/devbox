"""Previews: a session's listening ports, each proxied on its own gateway port."""
import asyncio
import contextlib
import os
import random
import socket
from unittest.mock import AsyncMock

import aiohttp
import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from devbox.gateway import previews, server
from devbox.runtime import runtime
from devbox.store import devbox_store as store
from devbox.store import settings_registry

SLOTS = 2


def _free_range(size):
    """The first of SIZE consecutive ports that are free now.

    They are below the ports the system hands out for port 0 (from 32768 on Linux, 49152 on macOS), or the test
    servers started next could take one: macOS hands them out in order. The start is random, so that test runs
    at the same time rarely try the same ports.
    """
    for _ in range(200):
        first = random.randrange(20000, 30000)
        with contextlib.suppress(OSError):
            for port in range(first, first + size):
                with socket.socket() as other:
                    other.bind(('127.0.0.1', port))
            return first
    raise RuntimeError('no free port range')


async def _echo(request):
    return web.json_response({'path': request.path_qs, 'method': request.method, 'headers': dict(request.headers),
                              'body': (await request.read()).decode()})


async def _cookies(request):
    response = web.Response(text='ok')
    response.set_cookie(server.COOKIE, 'stolen')
    response.set_cookie('theirs', '1')
    return response


async def _clear(request):
    return web.Response(text='ok', headers={'Clear-Site-Data': '"cookies"'})


async def _authorization(request):
    return web.json_response(request.headers.getall('Authorization', []))


async def _redirect(request):
    raise web.HTTPFound(f'http://localhost:{request.url.port}/after?x=1')


async def _events(request):
    response = web.StreamResponse(headers={'Content-Type': 'text/event-stream'})
    await response.prepare(request)
    await response.write(b'data: first\n\n')
    await asyncio.sleep(30)
    return response


async def _socket(request):
    ws = web.WebSocketResponse(protocols=['chat'])
    await ws.prepare(request)
    async for message in ws:
        await ws.send_str(request.headers.get('Origin', '') + ' ' + message.data)
    return ws


def _upstream_app():
    app = web.Application()
    app.router.add_get('/cookies', _cookies)
    app.router.add_get('/redirect', _redirect)
    app.router.add_get('/clear', _clear)
    app.router.add_get('/authorization', _authorization)
    app.router.add_get('/events', _events)
    app.router.add_get('/ws', _socket)
    app.router.add_route('*', '/{path:.*}', _echo)
    return app


def _entry(port, address='127.0.0.1'):
    return {'port': port, 'address': address, 'pid': 1, 'command': 'python -m http.server'}


class Gateway:
    def __init__(self, client, app, rt, port, listening):
        self.client, self.app, self.rt, self.port, self.listening = client, app, rt, port, listening

    def cookie(self):
        return {'Cookie': f"{server.COOKIE}={self.app['token']}"}

    async def open(self, name='one', port=None):
        """The preview's base URL, from the stable link."""
        response = await self.client.get(f'/preview/{name}/{port or self.port}', headers=self.cookie(),
                                         allow_redirects=False)
        assert response.status == 302, await response.text()
        return response.headers['Location'].rstrip('/')


@contextlib.asynccontextmanager
async def _gateway(tmp_path, monkeypatch, **env):
    for key in [k for k in os.environ if k.startswith('DEVBOX_')]:
        monkeypatch.delenv(key)
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    monkeypatch.setenv('DEVBOX_BIND_HOST', '127.0.0.1')
    first = _free_range(SLOTS)
    monkeypatch.setenv('DEVBOX_PREVIEW_PORTS', f'{first}-{first + SLOTS - 1}')
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    async with TestServer(_upstream_app(), host='127.0.0.1') as upstream:
        rt = runtime.Runtime()
        for number, name in enumerate(('one', 'two')):
            rt.sessions[name] = {'name': name, 'port': 7697 + number, 'connection': 'stopped', 'environment': 'local',
                                 'target': {'type': 'local'}, 'cwd': str(tmp_path), 'started_at': 1}
        rt.ensure = AsyncMock(side_effect=AssertionError('A preview must not start a terminal'))
        listening = {'one': [_entry(upstream.port)], 'two': []}

        async def listed(name):
            return listening.get(name, [])
        rt.listening = listed
        app = server.create_app(rt)
        async with TestClient(TestServer(app, host='127.0.0.1')) as client:
            yield Gateway(client, app, rt, upstream.port, listening)


@pytest_asyncio.fixture
async def gateway(tmp_path, monkeypatch):
    async with _gateway(tmp_path, monkeypatch) as served:
        yield served


@pytest_asyncio.fixture
async def browser():
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as session:
        yield session


@pytest.mark.asyncio
async def test_listing_ports_names_their_scope_and_stable_link(gateway):
    gateway.listening['one'] = [_entry(9, '0.0.0.0'), _entry(gateway.port)]
    response = await gateway.client.get('/api/sessions/one/ports', headers=gateway.cookie())
    body = await response.json()
    assert body['previews'] == {'enabled': True, 'reason': ''}
    assert [(p['port'], p['scope'], p['preview']) for p in body['ports']] == [
        (9, 'all', {'path': '/preview/one/9'}), (gateway.port, 'loopback', {'path': f'/preview/one/{gateway.port}'})]


@pytest.mark.asyncio
async def test_unknown_ports_are_null(gateway):
    gateway.listening['one'] = None
    body = await (await gateway.client.get('/api/sessions/one/ports', headers=gateway.cookie())).json()
    assert body['ports'] is None


@pytest.mark.asyncio
async def test_the_stable_link_needs_the_token(gateway):
    response = await gateway.client.get(f'/preview/one/{gateway.port}', allow_redirects=False)
    assert response.headers['Location'] == '/login'


@pytest.mark.asyncio
async def test_a_port_the_session_does_not_own_is_404(gateway):
    response = await gateway.client.get(f'/preview/two/{gateway.port}', headers=gateway.cookie(), allow_redirects=False)
    assert response.status == 404


@pytest.mark.asyncio
async def test_a_preview_needs_the_token_and_its_own_origin(gateway, browser):
    url = await gateway.open()
    async with browser.get(url + '/') as response:
        assert response.status == 401
    foreign = {**gateway.cookie(), 'Origin': 'http://127.0.0.1:1'}
    async with browser.post(url + '/', headers=foreign) as response:
        assert response.status == 403
    async with browser.get(url + '/', headers={'Authorization': 'Bearer ' + gateway.app['token']}) as response:
        assert response.status == 200


@pytest.mark.asyncio
async def test_the_previewed_server_never_sees_the_token(gateway, browser):
    url = await gateway.open()
    token = gateway.app['token']
    headers = {'Cookie': f'{server.COOKIE}={token}; app=1', 'Authorization': 'Bearer ' + token, 'Origin': url}
    async with browser.post(url + '/a%20b?q=1', headers=headers, data='hello') as response:
        seen = await response.json()
    assert token not in str(seen)
    assert seen['headers']['Cookie'] == 'app=1'
    assert seen['headers']['Host'] == f'127.0.0.1:{gateway.port}'
    assert seen['headers']['Origin'] == f'http://127.0.0.1:{gateway.port}'
    assert (seen['method'], seen['path'], seen['body']) == ('POST', '/a%20b?q=1', 'hello')


@pytest.mark.asyncio
async def test_a_bare_token_does_not_sign_in(gateway, browser):
    url = await gateway.open()
    async with browser.get(url + '/authorization', headers={'Authorization': gateway.app['token']}) as response:
        assert response.status == 401


@pytest.mark.asyncio
@pytest.mark.parametrize('form', ['{}', 'bearer {}', 'Token {}', 'Bearer  {}'])
async def test_no_form_of_the_token_is_forwarded_beside_the_cookie(gateway, browser, form):
    url = await gateway.open()
    headers = {**gateway.cookie(), 'Authorization': form.format(gateway.app['token'])}
    async with browser.get(url + '/authorization', headers=headers) as response:
        assert await response.json() == []


@pytest.mark.asyncio
@pytest.mark.parametrize('token_first', [True, False])
async def test_a_repeated_authorization_header_loses_only_the_token(gateway, browser, token_first):
    url = await gateway.open()
    ours, theirs = 'Bearer ' + gateway.app['token'], 'Custom the-apps-own-value'
    headers = [('Authorization', value) for value in ((ours, theirs) if token_first else (theirs, ours))]
    async with browser.get(url + '/authorization', headers=headers) as response:
        assert response.status == 200
        assert await response.json() == [theirs]


@pytest.mark.asyncio
async def test_a_server_that_stops_while_a_request_is_in_flight_is_404(gateway, browser):
    url = await gateway.open()
    answers = [gateway.listening['one']]

    async def listed_once(name):
        return answers.pop() if answers else []
    gateway.rt.listening = listed_once
    async with browser.get(url + '/', headers=gateway.cookie()) as response:
        assert response.status == 404


@pytest.mark.asyncio
async def test_the_previewed_server_cannot_clear_the_sign_in(gateway, browser):
    url = await gateway.open()
    async with browser.get(url + '/clear', headers=gateway.cookie()) as response:
        assert 'Clear-Site-Data' not in response.headers


@pytest.mark.asyncio
async def test_the_previewed_server_cannot_set_the_devbox_cookie(gateway, browser):
    url = await gateway.open()
    async with browser.get(url + '/cookies', headers=gateway.cookie()) as response:
        assert [c.split('=')[0] for c in response.headers.getall('Set-Cookie')] == ['theirs']


@pytest.mark.asyncio
async def test_a_redirect_to_itself_stays_on_the_preview(gateway, browser):
    url = await gateway.open()
    async with browser.get(url + '/redirect', headers=gateway.cookie(), allow_redirects=False) as response:
        assert response.headers['Location'] == '/after?x=1'


@pytest.mark.asyncio
async def test_a_stream_arrives_before_it_ends(gateway, browser):
    url = await gateway.open()
    async with browser.get(url + '/events', headers=gateway.cookie()) as response:
        assert await asyncio.wait_for(response.content.readline(), 5) == b'data: first\n'


@pytest.mark.asyncio
async def test_websockets_are_relayed(gateway, browser):
    url = await gateway.open()
    async with browser.ws_connect(url + '/ws', headers={**gateway.cookie(), 'Origin': url}, protocols=['chat']) as ws:
        assert ws.protocol == 'chat'
        await ws.send_str('hi')
        assert (await ws.receive_str(timeout=5)) == f'http://127.0.0.1:{gateway.port} hi'


@pytest.mark.asyncio
async def test_a_closed_port_is_404_and_the_slot_is_kept_for_its_return(gateway, browser):
    url = await gateway.open()
    owned = gateway.listening['one']
    gateway.listening['one'] = []
    async with browser.get(url + '/', headers=gateway.cookie()) as response:
        assert response.status == 404
    gateway.listening['one'] = owned
    assert await gateway.open() == url


@pytest.mark.asyncio
async def test_a_new_session_with_the_same_name_does_not_inherit_a_preview(gateway, browser):
    url = await gateway.open()
    store.update_meta('one', {'uid': 'another-session'})
    async with browser.get(url + '/', headers=gateway.cookie()) as response:
        assert response.status == 404


@pytest.mark.asyncio
async def test_a_full_pool_reuses_only_a_slot_whose_port_is_gone(gateway):
    gateway.listening['two'] = [_entry(1001), _entry(1002)]
    first = await gateway.open()
    await gateway.open('two', 1001)
    full = await gateway.client.get('/preview/two/1002', headers=gateway.cookie(), allow_redirects=False)
    assert full.status == 503
    gateway.listening['one'] = []
    assert await gateway.open('two', 1002) == first


@pytest.mark.asyncio
async def test_a_slot_another_program_holds_is_skipped(gateway):
    first = gateway.app['previews'].slots[0]
    with socket.socket() as taken:
        taken.bind(('127.0.0.1', first))
        taken.listen()
        assert (await gateway.open()).endswith(f':{first + 1}')


@pytest.mark.asyncio
@pytest.mark.parametrize('env,reason', [({'DEVBOX_AUTH_MODE': 'proxy'}, 'access token'),
                                        ({'DEVBOX_PREVIEW_PORTS': ''}, 'DEVBOX_PREVIEW_PORTS')])
async def test_previews_can_be_off(tmp_path, monkeypatch, env, reason):
    async with _gateway(tmp_path, monkeypatch, **env) as gateway:
        body = await (await gateway.client.get('/api/sessions/one/ports', headers=gateway.cookie())).json()
        assert body['previews']['enabled'] is False and reason in body['previews']['reason']
        assert reason in body['ports'][0]['preview']['reason']
        response = await gateway.client.get(f'/preview/one/{gateway.port}', headers=gateway.cookie(),
                                            allow_redirects=False)
        assert response.status == 503


@pytest.mark.parametrize('address,local,remote', [
    ('127.0.0.1', '127.0.0.1', True), ('0.0.0.0', '127.0.0.1', True), ('::', '::1', True),
    ('::1', '::1', False), ('127.0.0.2', '127.0.0.2', False), ('::ffff:127.0.0.1', '127.0.0.1', True)])
def test_where_a_bind_address_is_reached(address, local, remote):
    assert previews.local_host([address]) == local
    assert previews.forwardable([address]) is remote


@pytest.mark.asyncio
async def test_open_in_devbox_chrome(gateway):
    gateway.rt.browser.status = lambda: {'available': True, 'running': False}
    gateway.rt.browser.open = AsyncMock(return_value={'status': 'opened', 'target': 'remote'})
    response = await gateway.client.post(f'/api/sessions/one/ports/{gateway.port}/open', headers=gateway.cookie(), json={})
    assert response.status == 200
    gateway.rt.browser.open.assert_awaited_once_with('one', f'http://127.0.0.1:{gateway.port}/', 'remote')


@pytest.mark.parametrize('value', ['7800', '7801-7800', '0-5', '1-70000', 'a-b', '7000-7200'])
def test_a_bad_port_range_is_refused(value):
    with pytest.raises(ValueError):
        settings_registry.parse_port_range(value)


def test_port_ranges_default_on_for_native_installs_only():
    assert settings_registry.get('general.preview_ports', {'DEVBOX_NATIVE': '1'}) == '7800-7809'
    assert settings_registry.get('general.preview_ports', {}) == ''
    assert settings_registry.parse_port_range('') == ''


@pytest.mark.asyncio
async def test_listening_reads_the_last_tick_or_the_remote_snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    rt = runtime.Runtime()
    rt.sessions = {'here': {'target': {'type': 'local'}}, 'there': {'target': {'type': 'ssh'}}}
    monkeypatch.setattr(type(rt.hub), 'fresh', property(lambda _: True))
    rt.hub.statuses['here'] = {'ports': [_entry(3000)]}
    assert await rt.listening('here') == [_entry(3000)]
    assert await rt.listening('there') is None  # no snapshot yet
    rt.remote_states['there'] = {'ports': [_entry(4000)]}
    assert await rt.listening('there') == [_entry(4000)]
