"""Pairing a sender from the dashboard and the CLI: user actions only, and the tokens never shown."""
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
from devbox.store import stats, stats_pairing, telemetry_catalog  # noqa: E402

TOKEN = 'dbxp_' + 'P41rT0kenValue' * 3
PAIR = {'url': 'https://collector.example.com', 'token': TOKEN, 'access_id': 'id.access', 'access_secret': 'acc3ss-s3cret'}


@pytest_asyncio.fixture
async def gateway(tmp_path, short_dir, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    monkeypatch.setenv('DEVBOX_CONFIG', str(tmp_path / 'config.toml'))
    monkeypatch.setenv('DEVBOX_SOCKET', os.path.join(short_dir, 'control.sock'))
    monkeypatch.setenv('DEVBOX_AUTH_MODE', 'token')
    for key in ('DO_NOT_TRACK', 'DEVBOX_TELEMETRY', 'DEVBOX_TELEMETRY_DEV'):
        monkeypatch.delenv(key, raising=False)
    async with TestClient(TestServer(server.create_app(runtime.Runtime()))) as client:
        client.session.headers['Authorization'] = 'Bearer ' + client.server.app['token']
        yield client


def origin(client):
    return {'Origin': 'http://%s:%d' % (client.server.host, client.server.port)}


@pytest.mark.asyncio
async def test_pairing_from_the_dashboard_starts_sending_and_shows_no_token(gateway, capsys):
    r = await gateway.post('/api/telemetry/pair', json=PAIR, headers=origin(gateway))
    assert r.status == 200
    shown = await r.json()
    assert shown['paired'] and shown['collector_host'] == 'collector.example.com' and shown['consent']['enabled']
    assert {e['name'] for e in shown['sent']} == set(telemetry_catalog.EVENTS)  # "What is sent" is the catalog
    doctor = (await (await gateway.get('/api/doctor')).json())['telemetry']
    assert doctor['paired'] and doctor['collector_host'] == 'collector.example.com' and doctor['token_set']
    assert set(doctor) >= {'enabled', 'source', 'paired', 'collector_host', 'last_push', 'paused', 'dev'}
    seen = json.dumps(shown) + json.dumps(doctor) + await (await gateway.get('/api/telemetry/pairing')).text()
    seen += ''.join(capsys.readouterr())
    assert TOKEN not in seen and 'acc3ss-s3cret' not in seen
    r = await gateway.post('/api/telemetry/unpair', json={}, headers=origin(gateway))
    assert r.status == 200 and not (await r.json())['paired'] and not stats_pairing.paired()


@pytest.mark.asyncio
async def test_a_bad_pairing_is_400_and_saves_nothing(gateway):
    for body in ({**PAIR, 'url': 'http://collector.example.com'}, {**PAIR, 'token': 'nope'}, {**PAIR, 'url': 5}):
        assert (await gateway.post('/api/telemetry/pair', json=body, headers=origin(gateway))).status == 400
    assert not stats_pairing.paired()


@pytest.mark.asyncio
async def test_pairing_needs_the_dashboard_origin(gateway):
    for path in ('/api/telemetry/pair', '/api/telemetry/unpair'):
        assert (await gateway.post(path, json=PAIR)).status == 403
    gateway.server.app['user_actions'] = 'access-only'
    assert (await gateway.post('/api/telemetry/pair', json=PAIR, headers=origin(gateway))).status == 403
    assert not stats_pairing.paired()


@pytest.mark.asyncio
async def test_pairing_is_refused_on_the_control_socket(gateway):
    socket = gateway.server.app['socket']
    site = web.UnixSite(gateway.server.runner, socket)
    await site.start()
    try:
        async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=socket)) as unix:
            for path in ('/api/telemetry/pair', '/api/telemetry/unpair', '/api/telemetry/pairing'):
                async with unix.post('http://devbox' + path, json=PAIR, headers={'Origin': 'http://devbox'}) as r:
                    assert r.status in (403, 405)
    finally:
        await site.stop()
    assert not stats_pairing.paired()


# The CLI.

def run_telemetry(monkeypatch, capsys, tmp_path, *argv, session=None):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_CONFIG', str(tmp_path / 'config.toml'))
    monkeypatch.setenv('DEVBOX_SOCKET', str(tmp_path / 's'))  # nothing listens: status must not reach a real gateway
    for key in ('DO_NOT_TRACK', 'DEVBOX_TELEMETRY', 'DEVBOX_TELEMETRY_DEV', 'DEVBOX_SESSION'):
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


def test_devbox_telemetry_pair_status_unpair(monkeypatch, capsys, tmp_path):
    (tmp_path / 'token').write_text(TOKEN + '\n')
    (tmp_path / 'secret').write_text('acc3ss-s3cret')
    code, out = run_telemetry(monkeypatch, capsys, tmp_path, 'pair', 'https://collector.example.com',
                              '--token-file', str(tmp_path / 'token'), '--access-id', 'id.access',
                              '--access-secret-file', str(tmp_path / 'secret'))
    assert not code and 'telemetry: on (consent.json)' in out.out
    code, out = run_telemetry(monkeypatch, capsys, tmp_path, 'status')
    assert 'paired with collector.example.com' in out.out and 'Access service token' in out.out
    assert 'last push: never' in out.out and 'next push:' in out.out
    assert TOKEN not in out.out + out.err and 'acc3ss-s3cret' not in out.out + out.err
    code, out = run_telemetry(monkeypatch, capsys, tmp_path, 'unpair')
    assert 'telemetry: off (unpaired)' in out.out
    assert 'not paired' in run_telemetry(monkeypatch, capsys, tmp_path, 'status')[1].out


def test_devbox_telemetry_pair_is_refused_inside_a_session(monkeypatch, capsys, tmp_path):
    (tmp_path / 'token').write_text(TOKEN)
    code, out = run_telemetry(monkeypatch, capsys, tmp_path, 'pair', 'https://collector.example.com',
                              '--token-file', str(tmp_path / 'token'), session='w1')
    assert code and 'not inside a session' in out.err
    assert not stats_pairing.paired()


def test_devbox_telemetry_pair_needs_a_url_and_a_token_file(monkeypatch, capsys, tmp_path):
    code, out = run_telemetry(monkeypatch, capsys, tmp_path, 'pair', 'https://collector.example.com')
    assert code and 'usage: devbox telemetry pair' in out.err


def test_status_shows_a_pause_and_the_collector_refusing_the_token(monkeypatch, capsys, tmp_path):
    (tmp_path / 'token').write_text(TOKEN)
    run_telemetry(monkeypatch, capsys, tmp_path, 'pair', 'https://collector.example.com', '--token-file', str(tmp_path / 'token'))
    pairing = stats_pairing.pairing_of(stats_pairing.read_state())
    stats_pairing.update_state(lambda s: {'pause_until': 4102444800}, pairing)
    assert 'paused by the collector until 2100-01-01' in run_telemetry(monkeypatch, capsys, tmp_path, 'status')[1].out
    stats_pairing.update_state(lambda s: {'unpaired_by_collector': True}, pairing)
    out = run_telemetry(monkeypatch, capsys, tmp_path, 'status')[1].out
    assert 'unpaired by the collector' in out and stats.telemetry_consent()['source'] == 'unpaired'
