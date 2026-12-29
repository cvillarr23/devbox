"""POST /api/stats/push and the collector routes: the push token's guard, caps, rate limit and the install selector."""
import gzip
import json
import os
import sys
from pathlib import Path

import aiohttp
import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.cli import cli  # noqa: E402
from devbox.gateway import server  # noqa: E402
from devbox.runtime import runtime  # noqa: E402
from devbox.store import stats  # noqa: E402
from devbox.store import stats_collector as collector  # noqa: E402

INSTALL = {'devbox_version': '0.33.0', 'deploy': 'native', 'platform': 'darwin', 'arch': 'arm64', 'env_types': ['local']}


def today():
    return stats._day()


def row(day=None, sessions=1):
    return {'day': day or today(), 'v': 1, 'closed': False, 'histograms': [],
            'counters': [{'name': 'agent.session', 'fields': {'role': 'worker', 'agent': 'claude', 'env_type': 'local'},
                          'value': sessions}]}


def envelope(*rows):
    return {'schema': 1, 'install': INSTALL, 'rows': list(rows or [row()])}


async def make_client(tmp_path, short_dir, monkeypatch, auth='token'):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    monkeypatch.setenv('DEVBOX_CONFIG', str(tmp_path / 'config.toml'))
    monkeypatch.setenv('DEVBOX_SOCKET', os.path.join(short_dir, 'control.sock'))
    monkeypatch.setenv('DEVBOX_AUTH_MODE', auth)
    collector._pushes.clear()
    app = server.create_app(runtime.Runtime())
    return TestClient(TestServer(app))


@pytest_asyncio.fixture
async def gateway(tmp_path, short_dir, monkeypatch):
    async with await make_client(tmp_path, short_dir, monkeypatch) as client:
        yield client


def dashboard_headers(client, origin=True):
    headers = {'Authorization': 'Bearer ' + client.server.app['token']} if client.server.app['token'] else {}
    if origin:
        headers['Origin'] = 'http://%s:%d' % (client.server.host, client.server.port)
    return headers


async def send(client, token, body, gzipped=True, headers=None):
    data = json.dumps(body).encode() if not isinstance(body, bytes) else body
    extra = {'Content-Encoding': 'gzip'} if gzipped else {}
    if gzipped:
        data = gzip.compress(data)
    return await client.post('/api/stats/push', data=data, headers={
        'Content-Type': 'application/json', **extra, **({'Authorization': 'Bearer ' + token} if token else {}), **(headers or {})})


def collecting(token_name='laptop'):
    collector.set_config({'collect': True})
    return collector.add(token_name)


def stored(name):
    path = Path(collector._rows_path(name))
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


@pytest.mark.asyncio
async def test_a_push_is_accepted_for_the_tokens_install(gateway):
    token = collecting()
    response = await send(gateway, token, envelope(row(sessions=3)))
    assert response.status == 200
    assert await response.json() == {'accepted': [today()], 'rejected': [], 'min_schema': 1}
    assert stored('laptop')[0]['counters'][0]['value'] == 3
    plain = await send(gateway, token, envelope(row(sessions=4)), gzipped=False)
    assert plain.status == 200 and stored('laptop')[0]['counters'][0]['value'] == 4


@pytest.mark.asyncio
@pytest.mark.parametrize('token', [None, 'dbxp_unknown', 'not-a-push-token'])
async def test_a_push_without_a_valid_token_gets_401(gateway, token):
    collecting()
    assert (await send(gateway, token, envelope())).status == 401


@pytest.mark.asyncio
async def test_the_dashboard_token_and_a_revoked_token_cant_push(gateway):
    token = collecting()
    assert (await send(gateway, gateway.server.app['token'], envelope())).status == 401
    collector.revoke('laptop')
    assert (await send(gateway, token, envelope())).status == 401
    assert stored('laptop') == []


@pytest.mark.asyncio
@pytest.mark.parametrize('auth', ['token', 'proxy'])
async def test_a_push_token_is_refused_on_every_other_route(tmp_path, short_dir, monkeypatch, auth):
    async with await make_client(tmp_path, short_dir, monkeypatch, auth) as client:
        await _push_token_refused(client, auth)


async def _push_token_refused(client, auth):
    token = collecting()
    headers = {'Authorization': 'Bearer ' + token}
    for method, path in (('GET', '/api/stats'), ('GET', '/api/sessions'), ('GET', '/api/settings'),
                         ('GET', '/api/stats/collector'), ('GET', '/api/stats/push'), ('GET', '/')):
        response = await client.request(method, path, headers=headers)
        assert response.status == 401, (auth, path)
    origin = dashboard_headers(client)['Origin']
    response = await client.post('/api/stats/installs', json={'name': 'evil'}, headers={**headers, 'Origin': origin})
    assert response.status == 401 and collector.install_for(token) == 'laptop'
    assert [i['name'] for i in collector.installs()] == ['laptop']


@pytest.mark.asyncio
async def test_a_name_in_the_body_cant_pick_another_install(gateway):
    token = collecting('laptop')
    collector.add('server')
    response = await send(gateway, token, {**envelope(), 'name': 'server'})
    assert response.status == 400
    assert stored('server') == [] and stored('laptop') == []


@pytest.mark.asyncio
async def test_bad_envelope_and_a_bad_row(gateway):
    token = collecting()
    for body in (b'not json', b'\xff\xfe', [1], {'schema': 1, 'rows': []}):
        assert (await send(gateway, token, body)).status == 400
    bad = {**row(), 'counters': [{'name': 'agent.session', 'fields': {'role': 'x', 'agent': 'claude', 'env_type': 'local'}, 'value': 1}]}
    response = await send(gateway, token, envelope(bad))
    found = await response.json()
    assert response.status == 200 and found['accepted'] == [] and found['rejected'][0]['day'] == today()
    assert stored('laptop') == []


@pytest.mark.asyncio
async def test_oversize_pushes_get_413(gateway):
    token = collecting()
    assert (await send(gateway, token, envelope(*[row()] * 15))).status == 413
    many = {**row(), 'counters': row()['counters'] * 2001}
    assert (await send(gateway, token, envelope(many))).status == 413
    noise = os.urandom(70 * 1024).hex()  # incompressible: over 64 KiB on the wire
    assert (await send(gateway, token, {**envelope(), 'pad': noise})).status == 413
    bomb = b'{"schema": 1, "pad": "' + b' ' * (600 * 1024) + b'"}'  # small gzipped, over 512 KiB decoded
    assert len(gzip.compress(bomb)) < 64 * 1024
    assert (await send(gateway, token, bomb)).status == 413
    assert stored('laptop') == []


@pytest.mark.asyncio
async def test_the_13th_push_in_an_hour_gets_429(gateway):
    token = collecting()
    for _ in range(12):
        assert (await send(gateway, token, envelope())).status == 200
    response = await send(gateway, token, envelope())
    assert response.status == 429 and int(response.headers['Retry-After']) > 0


@pytest.mark.asyncio
async def test_a_collector_that_isnt_collecting_answers_503(gateway):
    token = collector.add('laptop')
    response = await send(gateway, token, envelope())
    assert response.status == 503 and response.headers['Retry-After'] == '3600'
    assert stored('laptop') == []


@pytest.mark.asyncio
async def test_pause_until_rides_on_the_reply(gateway):
    token = collecting()
    collector.set_config({'pause_until': '2999-01-01T00:00:00Z'})
    assert (await (await send(gateway, token, envelope())).json())['pause_until'] == '2999-01-01T00:00:00Z'


@pytest.mark.asyncio
async def test_collector_routes_are_user_actions(gateway):
    headers = dashboard_headers(gateway)
    response = await gateway.post('/api/stats/installs', json={'name': 'laptop'}, headers=headers)
    added = await response.json()
    assert response.status == 201 and added['name'] == 'laptop' and added['token'].startswith('dbxp_')
    assert (await gateway.post('/api/stats/installs', json={'name': 'this'}, headers=headers)).status == 400
    response = await gateway.patch('/api/stats/collector', json={'collect': True, 'min_schema': 1}, headers=headers)
    found = await response.json()
    assert response.status == 200 and found['collect'] is True and found['installs'][0]['name'] == 'laptop'
    assert found['schemas'] == list(collector.MIN_SCHEMAS)
    assert 'token_sha256' not in json.dumps(found)
    assert (await send(gateway, added['token'], envelope())).status == 200
    response = await gateway.get('/api/stats/collector', headers=headers)
    assert (await response.json())['installs'][0]['last_install'] == INSTALL
    response = await gateway.delete('/api/stats/installs/laptop', json={'keep_token': True}, headers=headers)
    assert response.status == 200 and stored('laptop') == [] and collector.install_for(added['token']) == 'laptop'
    assert (await gateway.post('/api/stats/installs/laptop/revoke', json={}, headers=headers)).status == 200
    assert (await gateway.post('/api/stats/installs/laptop/revoke', json={}, headers=headers)).status == 404
    assert (await gateway.delete('/api/stats/installs/nobody', headers=headers)).status == 404
    no_origin = dashboard_headers(gateway, origin=False)
    assert (await gateway.post('/api/stats/installs', json={'name': 'other'}, headers=no_origin)).status == 403
    assert (await gateway.patch('/api/stats/collector', json={'collect': False}, headers=no_origin)).status == 403


@pytest.mark.asyncio
async def test_collector_routes_are_refused_on_the_control_socket(gateway):
    socket = gateway.server.app['socket']
    site = web.UnixSite(gateway.server.runner, socket)
    await site.start()
    try:
        async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=socket)) as unix:
            async with unix.post('http://devbox/api/stats/installs', json={'name': 'laptop'}) as r:
                assert r.status == 403
            async with unix.get('http://devbox/api/stats/collector') as r:
                assert r.status == 403
            async with unix.get('http://devbox/api/stats?since=1&install=all') as r:
                assert r.status == 200
    finally:
        await site.stop()
    assert collector.installs() == []


@pytest.mark.asyncio
async def test_stats_reads_an_install_or_all(gateway):
    token = collecting()
    await send(gateway, token, envelope(row(sessions=2)))
    headers = dashboard_headers(gateway, origin=False)
    found = await (await gateway.get('/api/stats?since=1&install=laptop', headers=headers)).json()
    assert found['install'] == 'laptop' and found['installs'] == ['laptop']
    assert found['summary']['sessions']['total'] == 2
    found = await (await gateway.get('/api/stats?since=1&install=all', headers=headers)).json()
    assert found['summary']['sessions']['total'] >= 2
    assert (await (await gateway.get('/api/stats?since=1', headers=headers)).json())['install'] == 'this'
    assert (await gateway.get('/api/stats?install=nobody', headers=headers)).status == 404


def run_cli(monkeypatch, capsys, *argv):
    monkeypatch.setattr(sys, 'argv', ['cli.py', 'devbox', 'stats', *argv])
    try:
        cli.main()
        code = 0
    except SystemExit as exc:
        code = exc.code
    out = capsys.readouterr()
    return code, out.out, out.err


def test_cli_adds_lists_revokes_and_forgets(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    code, out, _ = run_cli(monkeypatch, capsys, 'add-install', 'laptop')
    token = next(word for word in out.split() if word.startswith('dbxp_'))
    assert code == 0 and collector.install_for(token) == 'laptop'
    code, out, _ = run_cli(monkeypatch, capsys, 'installs')
    assert code == 0 and 'laptop' in out and 'never' in out and token not in out
    assert run_cli(monkeypatch, capsys, 'add-install', 'this')[0] == 1
    assert run_cli(monkeypatch, capsys, 'revoke', 'laptop')[0] == 0 and collector.install_for(token) is None
    code, _, err = run_cli(monkeypatch, capsys, 'forget', 'laptop')
    assert code == 1 and 'no install' in err


def test_cli_refuses_to_change_installs_inside_a_session(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_SESSION', 'worker-1')
    code, _, err = run_cli(monkeypatch, capsys, 'add-install', 'laptop')
    assert code == 1 and 'not inside a session' in err and collector.installs() == []
    assert run_cli(monkeypatch, capsys, 'installs')[0] == 0
