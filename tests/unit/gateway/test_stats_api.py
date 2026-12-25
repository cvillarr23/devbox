"""GET /api/stats: the local usage, cost and reliability report, for the dashboard and, over the control socket, `devbox stats`."""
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


@pytest_asyncio.fixture
async def dashboard(tmp_path, short_dir, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    monkeypatch.setenv('DEVBOX_CONFIG', str(tmp_path / 'config.toml'))
    monkeypatch.setenv('DEVBOX_SOCKET', os.path.join(short_dir, 'control.sock'))
    rt = runtime.Runtime()
    app = server.create_app(rt)
    async with TestClient(TestServer(app), headers={'Authorization': 'Bearer ' + app['token']}) as client:
        yield client, rt


@pytest.mark.asyncio
async def test_stats_reports_the_rollup_and_checks_since(dashboard):
    client, rt = dashboard
    rt.hub.meter.observe(0.01)
    response = await client.get('/api/stats?since=3')
    assert response.status == 200 and response.headers['Cache-Control'] == 'no-store'
    body = await response.json()
    assert body['since'] == 3 and len(body['days']) == 3
    assert body['summary']['reliability']['tick']['count'] >= 1  # the meter's unflushed ticks count (the poll loop adds its own)
    assert (await (await client.get('/api/stats')).json())['since'] == 7
    for bad in ('0', '401', 'x'):
        assert (await client.get('/api/stats?since=' + bad)).status == 400


@pytest.mark.asyncio
async def test_stats_is_open_to_the_control_socket(dashboard):
    client, _ = dashboard
    socket = client.server.app['socket']
    site = web.UnixSite(client.server.runner, socket)
    await site.start()
    try:
        async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=socket)) as unix:
            async with unix.get('http://devbox/api/stats?since=1') as r:
                assert r.status == 200 and (await r.json())['since'] == 1
    finally:
        await site.stop()


SUMMARY = {
    'sessions': {'total': 4, 'by_role': {'pm': 1, 'worker': 3}, 'by_agent': {'claude': 3, 'codex': 1},
                 'by_env_type': {'local': 4}, 'lifetime_seconds': {'p50': 5400, 'p90': None}, 'prs_merged': 2},
    'cost': {'usd': 12.5, 'by_family': {'opus-5-5': 12.0, 'sonnet-5': 0.5}, 'by_role': {'pm': 4.0, 'worker': 8.5},
             'per_merged_pr': 6.25, 'tokens': {'opus-5-5': {'input': 1200, 'output': 3_400_000, 'read': 0, 'write': 0}}},
    'reliability': {'sessions': 4, 'counts': {'stuck': 1, 'tool_failures': 6},
                    'per_100_sessions': {'stuck': 25.0, 'tool_failures': 150.0},
                    'tick': {'count': 100, 'p50': 0.014, 'p95': 0.041, 'failures': 0}},
    'per_day': [{'day': '2026-12-24', 'sessions': 4, 'prs_merged': 2, 'cost_usd': 12.5, 'cost_by_role': {}, 'tokens': 3_401_200, 'errors': 1}],
}


def run_stats(monkeypatch, capsys, *argv):
    asked = []
    monkeypatch.setattr(cli, 'request', lambda path, data=None: asked.append(path) or {'since': 7, 'days': [], 'summary': SUMMARY})
    monkeypatch.setattr('sys.argv', ['cli.py', 'devbox', 'stats', *argv])
    cli.main()
    return asked, capsys.readouterr().out


def test_devbox_stats_prints_the_summary(monkeypatch, capsys):
    asked, out = run_stats(monkeypatch, capsys, '--since', '30')
    assert asked == ['/api/stats?since=30']
    assert 'Sessions      4 (pm 1, worker 3)' in out
    assert 'Lifetime      p50 1h30m, p90 -' in out
    assert '$12.50' in out and 'per merged PR $6.25' in out
    assert 'opus-5-5' in out and '3.4M out' in out
    assert 'stuck' in out and '25.0' in out
    assert 'Status tick   p50 14 ms, p95 41 ms, 0 failed of 100' in out


def test_devbox_stats_json(monkeypatch, capsys):
    _, out = run_stats(monkeypatch, capsys, '--json')
    assert json.loads(out)['summary'] == SUMMARY


ORIGIN = lambda client: {'Origin': f'http://{client.host}:{client.port}'}  # noqa: E731


@pytest.mark.asyncio
async def test_telemetry_consent_round_trip_and_origin(dashboard, monkeypatch):
    client, _ = dashboard
    monkeypatch.delenv('DO_NOT_TRACK', raising=False)
    monkeypatch.delenv('DEVBOX_TELEMETRY', raising=False)
    assert (await (await client.get('/api/telemetry/consent')).json())['enabled'] is False
    assert (await client.post('/api/telemetry/consent', json={'enabled': True})).status == 403  # no Origin
    r = await client.post('/api/telemetry/consent', json={'enabled': True}, headers=ORIGIN(client))
    assert r.status == 200 and (await r.json())['source'] == 'consent.json'
    assert (await client.post('/api/telemetry/consent', json={'enabled': 'yes'}, headers=ORIGIN(client))).status == 400
    monkeypatch.setenv('DO_NOT_TRACK', '1')
    assert (await client.post('/api/telemetry/consent', json={'enabled': True}, headers=ORIGIN(client))).status == 400
    assert (await (await client.get('/api/doctor')).json())['telemetry'] == {'enabled': False, 'source': 'DO_NOT_TRACK'}


@pytest.mark.asyncio
async def test_telemetry_consent_is_refused_on_the_control_socket(dashboard):
    client, _ = dashboard
    socket = client.server.app['socket']
    site = web.UnixSite(client.server.runner, socket)
    await site.start()
    try:
        async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=socket)) as unix:
            async with unix.post('http://devbox/api/telemetry/consent', json={'enabled': True},
                                 headers={'Origin': 'http://devbox'}) as r:
                assert r.status == 403
    finally:
        await site.stop()


def run_telemetry(monkeypatch, capsys, tmp_path, *argv, session=None):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_CONFIG', str(tmp_path / 'config.toml'))
    for key in ('DO_NOT_TRACK', 'DEVBOX_TELEMETRY', 'DEVBOX_SESSION'):
        monkeypatch.delenv(key, raising=False)
    if session:
        monkeypatch.setenv('DEVBOX_SESSION', session)
    monkeypatch.setattr('sys.argv', ['cli.py', 'devbox', 'telemetry', *argv])
    code = None
    try:
        cli.main()
    except SystemExit as e:
        code = e.code
    return code, capsys.readouterr()


def test_devbox_telemetry_on_off_status(monkeypatch, capsys, tmp_path):
    assert 'telemetry: off (default)' in run_telemetry(monkeypatch, capsys, tmp_path)[1].out
    assert 'telemetry: on (consent.json)' in run_telemetry(monkeypatch, capsys, tmp_path, 'on')[1].out
    assert 'telemetry: off (consent.json)' in run_telemetry(monkeypatch, capsys, tmp_path, 'off')[1].out


def test_devbox_telemetry_on_is_refused_inside_a_session(monkeypatch, capsys, tmp_path):
    code, out = run_telemetry(monkeypatch, capsys, tmp_path, 'on', session='w1')
    assert code and 'not inside a session' in out.err
    assert 'telemetry: off (default)' in run_telemetry(monkeypatch, capsys, tmp_path, 'status', session='w1')[1].out


# The dashboard's counts and the client header.

@pytest.mark.asyncio
async def test_the_ui_route_is_dashboard_only_capped_and_counts_only_named_events(dashboard, monkeypatch):
    client, _ = dashboard
    stats.reset_live()
    monkeypatch.setattr(stats, 'UI_EVENTS', ('agent.compact',))
    path = '/api/telemetry/ui'
    assert (await client.post(path, json={'events': []})).status == 403  # no Origin
    good = {'name': 'agent.compact', 'fields': {'role': 'pm'}}
    bad = [{'name': 'agent.cost_usd', 'fields': {'family': 'opus', 'role': 'pm'}}, {'name': 'agent.compact', 'fields': {'role': 'a@b.c'}},
           {'name': 'agent.compact', 'fields': {'name': 'x', 'value': 9}}, 'text', {'name': 'agent.compact', 'fields': 3}]
    r = await client.post(path, json={'events': [good, *bad]}, headers=ORIGIN(client))
    assert r.status == 200 and (await r.json())['accepted'] == 6
    assert (await client.post(path, json={'events': 'x'}, headers=ORIGIN(client))).status == 400
    assert (await client.post(path, json={'events': [good] * 51}, headers=ORIGIN(client))).status == 200
    assert (await client.post(path, data=json.dumps({'events': [good], 'pad': 'x' * 9000}),
                              headers={**ORIGIN(client), 'Content-Type': 'application/json'})).status == 413
    day = stats.report(1)['days'][0]
    counted = {(c['name'], tuple(c['fields'].items())): c['value'] for c in day['counters']}
    assert counted[('agent.compact', (('role', 'pm'),))] == 51
    assert counted[('telemetry.dropped', (('reason', 'bad_request'),))] == 3
    assert counted[('telemetry.dropped', (('reason', 'bad_field'),))] == 2
    assert counted[('telemetry.dropped', (('reason', 'cap'),))] == 1
    stats.reset_live()


@pytest.mark.asyncio
async def test_the_gateway_classifies_a_request_by_client_header_and_route_template(tmp_path, short_dir, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    monkeypatch.setenv('DEVBOX_CONFIG', str(tmp_path / 'config.toml'))
    monkeypatch.setenv('DEVBOX_SOCKET', os.path.join(short_dir, 'control.sock'))
    app = server.create_app(runtime.Runtime())

    async def probe(request):
        return web.json_response(request['client_route'])
    app.router.add_get('/api/probe/{secret}', probe)
    async with TestClient(TestServer(app), headers={'Authorization': 'Bearer ' + app['token']}) as client:
        async def seen(path, client_header=None):
            headers = {'X-Devbox-Client': client_header} if client_header else {}
            return await (await client.get(path, headers=headers)).json()
        assert await seen('/api/probe/alice-fix-login', 'mcp') == ['mcp', 'probe']  # the template, not the path
        assert await seen('/api/probe/x', 'cli') == ['cli', 'probe']
        assert await seen('/api/probe/x', 'alice@example.com') == ['other', 'probe']
        assert await seen('/api/probe/x') == ['other', 'probe']


def test_the_cli_names_itself_and_the_mcp_server_names_itself(monkeypatch):
    monkeypatch.delenv('DEVBOX_CLIENT', raising=False)
    assert cli.client() == 'cli'
    monkeypatch.setenv('DEVBOX_CLIENT', 'mcp')
    assert cli.client() == 'mcp'
    monkeypatch.setenv('DEVBOX_CLIENT', 'anything-else')
    assert cli.client() == 'cli'
