"""GET /api/stats/export: the export token's guard, and the user actions that create and revoke it."""
import json
import sys
from pathlib import Path

import aiohttp
import pytest
from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from devbox.store import stats_collector as collector  # noqa: E402
from devbox.store import stats_export  # noqa: E402
from test_stats_push import collecting, dashboard_headers, envelope, gateway, make_client, send  # noqa: E402,F401

EXPORT = '/api/stats/export'
MODES = ['token', 'proxy']
OTHER_ROUTES = (('GET', '/api/stats'), ('GET', '/api/sessions'), ('GET', '/api/settings'), ('GET', '/api/stats/collector'),
                ('GET', '/api/stats/export/'), ('HEAD', EXPORT), ('POST', EXPORT), ('GET', '/'), ('GET', '/healthz'))


def bearer(token):
    return {'Authorization': 'Bearer ' + token}


@pytest.mark.asyncio
@pytest.mark.parametrize('auth', MODES)
async def test_the_export_token_reads_the_rows_and_nothing_about_tokens(tmp_path, short_dir, monkeypatch, auth):
    async with await make_client(tmp_path, short_dir, monkeypatch, auth) as client:
        await send(client, collecting(), envelope())
        response = await client.get(EXPORT + '?since=1&install=all', headers=bearer(stats_export.create()))
        text = await response.text()
        assert response.status == 200 and response.headers['Cache-Control'] == 'no-store'
        assert [r['install'] for r in json.loads(text) if r['name'] == 'agent.session'] == ['laptop']
        for secret in ('token', 'sha256', 'last_push', 'stats.push'):
            assert secret not in text


@pytest.mark.asyncio
@pytest.mark.parametrize('auth', MODES)
async def test_only_a_live_export_token_reads_the_export(tmp_path, short_dir, monkeypatch, auth):
    async with await make_client(tmp_path, short_dir, monkeypatch, auth) as client:
        push_token, token = collecting(), stats_export.create()
        dashboard = client.server.app['token']
        refused = [{}, bearer(push_token), bearer('dbxe_unknown')] + ([bearer(dashboard)] if dashboard else [])
        for headers in refused:
            assert (await client.get(EXPORT, headers=headers)).status == 401, headers
        assert (await client.get(EXPORT, headers=bearer(token))).status == 200
        stats_export.revoke()
        assert (await client.get(EXPORT, headers=bearer(token))).status == 401


@pytest.mark.asyncio
@pytest.mark.parametrize('auth', MODES)
async def test_an_export_token_is_refused_on_every_other_route(tmp_path, short_dir, monkeypatch, auth):
    async with await make_client(tmp_path, short_dir, monkeypatch, auth) as client:
        collecting()
        token = stats_export.create()
        for method, path in OTHER_ROUTES:
            response = await client.request(method, path, headers=bearer(token), allow_redirects=False)
            assert response.status == 401, (auth, method, path)
        assert (await send(client, token, envelope())).status == 401
        headers = {**dashboard_headers(client), **bearer(token)}
        assert (await client.post('/api/stats/export-token/revoke', json={}, headers=headers)).status == 401
        assert stats_export.token_ok(token)


@pytest.mark.asyncio
async def test_the_export_answers_its_errors(gateway, monkeypatch):
    headers = bearer(stats_export.create())
    assert (await gateway.get(EXPORT + '?install=nobody', headers=headers)).status == 404
    assert (await gateway.get(EXPORT + '?since=401', headers=headers)).status == 400
    monkeypatch.setattr(stats_export, 'MAX_RECORDS', -1)
    assert (await gateway.get(EXPORT, headers=headers)).status == 413


@pytest.mark.asyncio
async def test_creating_and_revoking_are_user_actions(gateway):
    headers = dashboard_headers(gateway)
    no_origin = dashboard_headers(gateway, origin=False)
    assert (await gateway.post('/api/stats/export-token', json={}, headers=no_origin)).status == 403
    assert (await (await gateway.get('/api/stats/collector', headers=headers)).json())['export'] is None
    response = await gateway.post('/api/stats/export-token', json={}, headers=headers)
    token = (await response.json())['token']
    assert response.status == 201 and stats_export.token_ok(token)
    assert (await gateway.post('/api/stats/export-token', json={}, headers=headers)).status == 400
    state = await (await gateway.get('/api/stats/collector', headers=headers)).json()
    assert set(state['export']) == {'created'} and token not in json.dumps(state)
    assert (await gateway.post('/api/stats/export-token/revoke', json={}, headers=no_origin)).status == 403
    response = await gateway.post('/api/stats/export-token/revoke', json={}, headers=headers)
    assert response.status == 200 and (await response.json())['export'] is None
    assert (await gateway.post('/api/stats/export-token/revoke', json={}, headers=headers)).status == 404
    assert collector.installs() == []


@pytest.mark.asyncio
async def test_access_only_keeps_a_token_holder_from_creating_an_export_token(gateway):
    gateway.server.app['user_actions'] = 'access-only'
    response = await gateway.post('/api/stats/export-token', json={}, headers=dashboard_headers(gateway))
    assert response.status == 403 and stats_export.view() is None


@pytest.mark.asyncio
async def test_the_control_socket_needs_the_token_and_cant_manage_it(gateway):
    socket = gateway.server.app['socket']
    site = web.UnixSite(gateway.server.runner, socket)
    await site.start()
    try:
        async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=socket)) as unix:
            async with unix.get('http://devbox' + EXPORT) as r:
                assert r.status == 401
            async with unix.post('http://devbox/api/stats/export-token', json={}) as r:
                assert r.status == 403
    finally:
        await site.stop()
    assert stats_export.view() is None
