"""GET /api/stats: the local usage, cost and reliability report, for the dashboard and, over the control socket, `devbox stats`."""
import json
import urllib.parse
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
from devbox.store import stats, stats_pairing, telemetry_scrub  # noqa: E402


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
    monkeypatch.setattr(cli, 'request', lambda path, data=None: asked.append(path) or {
        'install': urllib.parse.parse_qs(urllib.parse.urlparse(path).query).get('install', ['this'])[0],
        'since': 7, 'days': [], 'summary': SUMMARY})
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


def test_devbox_stats_install_asks_for_it_and_says_where_the_numbers_come_from(monkeypatch, capsys):
    asked, out = run_stats(monkeypatch, capsys, '--install', 'my laptop')
    assert asked == ['/api/stats?since=7&install=my%20laptop']
    assert 'nothing leaves this machine' not in out and 'my laptop pushed here' in out
    asked, out = run_stats(monkeypatch, capsys, '--install', 'all')
    assert asked == ['/api/stats?since=7&install=all'] and 'every install that pushes' in out


def test_devbox_stats_unknown_install_fails_with_the_servers_message(monkeypatch, capsys):
    def refuse(path, data=None):
        raise RuntimeError('no install named nobody')
    monkeypatch.setattr(cli, 'request', refuse)
    monkeypatch.setattr('sys.argv', ['cli.py', 'devbox', 'stats', '--install', 'nobody'])
    with pytest.raises(SystemExit) as exited:
        cli.main()
    assert exited.value.code == 1
    assert 'no install named nobody' in capsys.readouterr().err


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
    stats_pairing.pair('https://collector.example.com', 'dbxp_' + 'a' * 43)
    assert (await client.post('/api/telemetry/consent', json={'enabled': True})).status == 403  # no Origin
    r = await client.post('/api/telemetry/consent', json={'enabled': True}, headers=ORIGIN(client))
    assert r.status == 200 and (await r.json())['source'] == 'consent.json'
    assert (await client.post('/api/telemetry/consent', json={'enabled': 'yes'}, headers=ORIGIN(client))).status == 400
    monkeypatch.setenv('DO_NOT_TRACK', '1')
    assert (await client.post('/api/telemetry/consent', json={'enabled': True}, headers=ORIGIN(client))).status == 400
    shown = (await (await client.get('/api/doctor')).json())['telemetry']
    assert {k: shown[k] for k in ('enabled', 'source', 'paired', 'collector_host', 'token_set')} == {
        'enabled': False, 'source': 'DO_NOT_TRACK', 'paired': True, 'collector_host': 'collector.example.com', 'token_set': True}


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
    monkeypatch.setenv('DEVBOX_SOCKET', str(tmp_path / 's'))  # nothing listens: status must not reach a real gateway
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
    assert 'telemetry: off (unpaired)' in run_telemetry(monkeypatch, capsys, tmp_path)[1].out
    code, out = run_telemetry(monkeypatch, capsys, tmp_path, 'on')
    assert code and 'pair this install' in out.err
    stats_pairing.pair('https://collector.example.com', 'dbxp_' + 'a' * 43)
    assert 'telemetry: on (consent.json)' in run_telemetry(monkeypatch, capsys, tmp_path, 'on')[1].out
    assert 'telemetry: off (consent.json)' in run_telemetry(monkeypatch, capsys, tmp_path, 'off')[1].out


def test_devbox_telemetry_on_is_refused_inside_a_session(monkeypatch, capsys, tmp_path):
    code, out = run_telemetry(monkeypatch, capsys, tmp_path, 'on', session='w1')
    assert code and 'not inside a session' in out.err
    assert 'telemetry: off (unpaired)' in run_telemetry(monkeypatch, capsys, tmp_path, 'status', session='w1')[1].out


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
    monkeypatch.setitem(cli._calling, 'command', None)
    assert cli.client() == 'cli'
    monkeypatch.setenv('DEVBOX_CLIENT', 'mcp')
    assert cli.client() == 'mcp'
    monkeypatch.setenv('DEVBOX_CLIENT', 'anything-else')
    assert cli.client() == 'cli'


def _counted(day):
    return {(c['name'], tuple(c['fields'].items())): c['value'] for c in day['counters']}


@pytest.mark.asyncio
async def test_a_cli_or_mcp_call_is_counted_by_command_or_tool_never_by_path(tmp_path, short_dir, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    monkeypatch.setenv('DEVBOX_CONFIG', str(tmp_path / 'config.toml'))
    monkeypatch.setenv('DEVBOX_SOCKET', os.path.join(short_dir, 'control.sock'))
    stats.reset_live()
    app = server.create_app(runtime.Runtime())

    async def probe(request):
        return web.json_response({'ok': True}, status=int(request.query.get('status', 200)))
    app.router.add_get('/api/probe/{secret}', probe)
    async with TestClient(TestServer(app), headers={'Authorization': 'Bearer ' + app['token']}) as client:
        await _call_with_clients(client)
    counted = _counted(stats.report(1)['days'][0])
    assert counted[('cli.command', (('command', 'msg.send'), ('result', 'ok')))] == 2
    assert counted[('cli.command', (('command', 'other'), ('result', 'ok')))] == 1
    assert counted[('mcp.tool', (('result', 'ok'), ('tool', 'needs_add')))] == 1
    assert counted[('mcp.tool', (('result', 'error'), ('tool', 'needs_add')))] == 1
    assert counted[('mcp.tool', (('result', 'refused'), ('tool', 'needs_add')))] == 1
    assert counted[('mcp.tool', (('result', 'ok'), ('tool', 'other')))] == 1
    assert sum(v for (n, _), v in counted.items() if n in ('cli.command', 'mcp.tool')) == 7  # none from the rest
    assert telemetry_scrub.scan(stats.report(1)['days'][0]['counters']) is None  # no name, path or address
    stats.reset_live()


async def _call_with_clients(client):
    for client_header, command, path in (
            ('cli', 'msg.send', '/api/probe/alice-fix-login'), ('cli', 'msg.send', '/api/probe/x'),
            ('cli', 'not-a-command', '/api/probe/x'), ('mcp', 'needs_add', '/api/probe/x'),
            ('mcp', 'needs_add', '/api/probe/x?status=400'), ('mcp', 'needs_add', '/api/probe/x?status=403'),
            ('mcp', 'alice@example.com', '/api/probe/x'), ('cli', None, '/api/probe/x'),
            ('alice', 'spawn', '/api/probe/x'), ('cli', 'spawn', '/healthz')):
        headers = {'X-Devbox-Client': client_header, **({'X-Devbox-Command': command} if command else {})}
        await client.get(path, headers=headers)


@pytest.mark.asyncio
async def test_the_dashboard_counts_a_feature_and_refuses_an_unknown_one(dashboard):
    client, rt = dashboard
    stats.reset_live()
    events = [{'name': 'ui.feature', 'fields': {'feature': 'pm_maximize'}},
              {'name': 'ui.feature', 'fields': {'feature': 'alice-fix-login'}}]
    assert (await client.post('/api/telemetry/ui', json={'events': events}, headers=ORIGIN(client))).status == 200
    counted = _counted(stats.report(1)['days'][0])
    assert counted[('ui.feature', (('feature', 'pm_maximize'),))] == 1
    assert counted[('telemetry.dropped', (('reason', 'bad_field'),))] == 1
    assert not any('alice' in json.dumps(k) for k in counted)
    stats.reset_live()


def test_the_cli_names_its_command_and_action_but_no_argument(monkeypatch):
    import argparse
    monkeypatch.delenv('DEVBOX_CLIENT', raising=False)
    monkeypatch.setitem(cli._calling, 'command', None)
    cli.name_command('msg', argparse.Namespace(action='send', words=['alice-fix-login', 'secret text']))
    assert cli.command() == 'msg.send' and cli.client() == 'cli'
    cli.name_command('spawn', argparse.Namespace(name='alice-fix-login', prompt='secret text'))
    assert cli.command() == 'spawn'
    assert cli._headers() == {'Content-Type': 'application/json', 'X-Devbox-Client': 'cli', 'X-Devbox-Command': 'spawn'}


def test_every_cli_command_is_in_the_telemetry_catalog():
    import re
    from devbox.store import telemetry_catalog
    named = set(re.findall(r"sub\.add_parser\('([a-z-]+)'", Path(cli.__file__).read_text()))
    named -= {'send', 'config', 'inbox', 'ack', 'who'}  # devbox msg's own, listed as msg.<action>
    top = {c.partition('.')[0] for c in telemetry_catalog.CLI_COMMANDS}
    assert named <= top, sorted(named - top)


@pytest.mark.asyncio
async def test_the_ui_route_buckets_a_switch_time_and_refuses_anything_else(dashboard):
    client, _ = dashboard
    stats.reset_live()
    sent = [{'name': 'perf.terminal_switch_seconds', 'value': 0.1, 'fields': {'env_type': 'ssh'}},  # on an edge: the lower bucket
            {'name': 'perf.terminal_switch_seconds', 'value': 'fast', 'fields': {'env_type': 'ssh'}},
            {'name': 'perf.terminal_switch_seconds', 'value': True, 'fields': {'env_type': 'ssh'}},
            {'name': 'perf.terminal_switch_seconds', 'value': float('nan'), 'fields': {'env_type': 'ssh'}},
            {'name': 'perf.terminal_switch_seconds', 'value': 1, 'fields': {'env_type': 'my-host'}},
            {'name': 'perf.terminal_switch_seconds', 'value': 1, 'fields': {'env_type': 'ssh', 'session': 'x'}},
            {'name': 'perf.spawn_seconds', 'value': 1, 'fields': {'env_type': 'ssh', 'agent': 'claude'}},  # not a UI event
            {'name': 'perf.ws_reconnect', 'fields': {'env_type': 'ssh', 'side': 'tree_stream'}},
            {'name': 'perf.ws_reconnect', 'fields': {'env_type': 'ssh', 'side': 'server'}}]  # the gateway's own count
    r = await client.post('/api/telemetry/ui', data=json.dumps({'events': sent}).replace('NaN', 'null'),
                          headers={**ORIGIN(client), 'Content-Type': 'application/json'})
    assert r.status == 200
    day = stats.report(1)['days'][0]
    (hist,) = day['histograms']
    assert hist['name'] == 'perf.terminal_switch_seconds' and hist['fields'] == {'env_type': 'ssh'}
    assert hist['counts'][2] == 1 and sum(hist['counts']) == 1  # 0.1 lands in the bucket 0.05 to 0.1
    counted = {(c['name'], tuple(c['fields'].items())): c['value'] for c in day['counters']}
    assert counted[('perf.ws_reconnect', (('env_type', 'ssh'), ('side', 'tree_stream')))] == 1
    assert counted[('telemetry.dropped', (('reason', 'bad_field'),))] == 6
    assert counted[('telemetry.dropped', (('reason', 'bad_request'),))] == 1
    stats.reset_live()


def test_devbox_stats_prints_what_failed(monkeypatch, capsys):
    reliability = {**SUMMARY['reliability'], 'stop_failures': {'rate_limit': 2, 'other': 1},
                   'tool_failures': {'by_tool': {'bash': 5, 'other': 1}, 'by_cause': {'exit_nonzero': 6}},
                   'tool_refusals': {'by_tool': {'bash': 2}},
                   'exceptions': {'hub': {'keyerror': 4}}}
    monkeypatch.setitem(SUMMARY, 'reliability', reliability)
    _, out = run_stats(monkeypatch, capsys)
    assert 'Stop failures       rate_limit 2, other 1' in out
    assert 'Failures by tool    bash 5, other 1' in out
    assert 'Failures by cause   exit_nonzero 6' in out
    assert 'Refusals by tool    bash 2' in out
    assert 'devbox exceptions   hub keyerror 4' in out


def test_devbox_stats_prints_the_ten_most_used_skills_by_name(monkeypatch, capsys):
    skills = {'skill-%02d' % i: 20 - i for i in range(11)}
    monkeypatch.setitem(SUMMARY, 'skills', {**skills, 'other': 99})
    _, out = run_stats(monkeypatch, capsys)
    line = next(line for line in out.splitlines() if line.startswith('Skills'))
    assert line.split(None, 1)[1].startswith('skill-00 20, skill-01 19') and line.endswith('skill-09 11, other 99')
    assert 'skill-10' not in out
