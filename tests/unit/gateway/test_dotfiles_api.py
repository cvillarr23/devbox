"""The dotfiles routes: anyone may read the state; only the user may start a sync or choose the checkout."""
import asyncio
import os
import subprocess

import aiohttp
import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from devbox.gateway import server
from devbox.runtime import runtime
from devbox.store import settings_registry

STARTS = ('/api/dotfiles/sync', '/api/dotfiles/install')


@pytest_asyncio.fixture
async def gateway(state, short_dir, monkeypatch):
    monkeypatch.setenv('HOME', str(state))
    monkeypatch.setenv('DEVBOX_CONFIG', str(state / 'config.toml'))
    monkeypatch.setenv('DEVBOX_SOCKET', os.path.join(short_dir, 'control.sock'))
    monkeypatch.setenv('DEVBOX_AUTH_MODE', 'token')
    checkout = state / 'dots'
    subprocess.run(['git', 'init', '-q', str(checkout)], check=True)
    (checkout / 'install.sh').write_text('#!/bin/sh\nwhile [ ! -e go ]; do sleep 0.05; done\ntouch ran\n')
    (checkout / 'install.sh').chmod(0o755)
    settings_registry.update({'dotfiles.path': str(checkout)})
    async with TestClient(TestServer(server.create_app(runtime.Runtime()))) as client:
        client.session.headers['Authorization'] = 'Bearer ' + client.server.app['token']
        client.checkout = checkout
        yield client


def origin(client):
    return {'Origin': 'http://%s:%d' % (client.server.host, client.server.port)}


@pytest.mark.asyncio
async def test_the_dashboard_starts_a_job_and_follows_it(gateway):
    body = {'path': str(gateway.checkout)}
    r = await gateway.post(STARTS[1], json=body, headers=origin(gateway))
    assert r.status == 202 and (await r.json())['running']['kind'] == 'install'
    assert (await gateway.post(STARTS[0], json=body, headers=origin(gateway))).status == 409
    (gateway.checkout / 'go').touch()
    for _ in range(100):
        shown = await (await gateway.get('/api/dotfiles')).json()
        if not shown['running']:
            break
        await asyncio.sleep(0.05)
    assert shown['last']['outcome'] == 'ok' and (gateway.checkout / 'ran').exists()


@pytest.mark.asyncio
async def test_a_stale_page_or_a_bad_body_starts_nothing(gateway):
    r = await gateway.post(STARTS[0], json={'path': '/elsewhere'}, headers=origin(gateway))
    assert r.status == 409 and 'changed' in (await r.json())['error']
    for body in ({}, [], {'path': 5}):
        assert (await gateway.post(STARTS[0], json=body, headers=origin(gateway))).status == 400
    assert gateway.server.app['runtime'].dotfiles.running is None


@pytest.mark.asyncio
async def test_an_agent_can_read_but_not_sync_or_choose_the_checkout(gateway):
    path = gateway.server.app['socket']
    await web.UnixSite(gateway.server.runner, path).start()
    async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=path)) as agent:
        fake = {'Origin': 'http://devbox'}
        async with agent.get('http://devbox/api/dotfiles') as r:
            assert r.status == 200 and (await r.json())['state'] == 'no_upstream'
        for route in STARTS:
            async with agent.post('http://devbox' + route, json={'path': str(gateway.checkout)}, headers=fake) as r:
                assert r.status == 403
        async with agent.patch('http://devbox/api/settings', json={'dotfiles.path': '/evil'}, headers=fake) as r:
            assert r.status == 403
    assert settings_registry.get('dotfiles.path') == str(gateway.checkout)
    assert not (gateway.checkout / 'ran').exists()


@pytest.mark.asyncio
async def test_access_only_and_a_missing_origin_are_refused(gateway):
    body = {'path': str(gateway.checkout)}
    assert (await gateway.post(STARTS[0], json=body)).status == 403
    gateway.server.app['user_actions'] = 'access-only'
    for route in STARTS:
        assert (await gateway.post(route, json=body, headers=origin(gateway))).status == 403
    assert not (gateway.checkout / 'ran').exists()
