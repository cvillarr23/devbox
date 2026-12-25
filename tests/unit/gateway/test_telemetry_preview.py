"""GET /api/telemetry/preview and /export, and `devbox telemetry show|export|status` over them."""
import asyncio
import json
import os
import sys
from pathlib import Path

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.cli import cli  # noqa: E402
from devbox.gateway import server  # noqa: E402
from devbox.runtime import runtime  # noqa: E402
from devbox.store import devbox_store as store  # noqa: E402
from devbox.store import stats  # noqa: E402

TOKEN = 'dbxp_SECRETTOKENVALUE'


@pytest_asyncio.fixture
async def dashboard(tmp_path, short_dir, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    monkeypatch.setenv('DEVBOX_CONFIG', str(tmp_path / 'config.toml'))
    monkeypatch.setenv('DEVBOX_SOCKET', os.path.join(short_dir, 'control.sock'))
    monkeypatch.delenv('DEVBOX_TELEMETRY_DEV', raising=False)
    app = server.create_app(runtime.Runtime())
    async with TestClient(TestServer(app), headers={'Authorization': 'Bearer ' + app['token']}) as client:
        yield client


@pytest.mark.asyncio
async def test_preview_is_the_next_push_with_consent_and_dev(dashboard, monkeypatch):
    state = Path(store.state_dir()) / stats.DIR
    state.mkdir(parents=True, exist_ok=True)
    (state / 'push-token').write_text(TOKEN)
    monkeypatch.setenv('DEVBOX_TELEMETRY_DEV', '1')
    response = await dashboard.get('/api/telemetry/preview')
    body = await response.json()
    assert response.status == 200 and response.headers['Cache-Control'] == 'no-store'
    assert set(body) == {'schema', 'install', 'rows', 'consent', 'dev'}
    assert body['dev'] is True and 'enabled' in body['consent']
    assert TOKEN not in json.dumps(body)


@pytest.mark.asyncio
async def test_export_is_a_download(dashboard):
    response = await dashboard.get('/api/telemetry/export')
    assert response.status == 200
    assert 'attachment' in response.headers['Content-Disposition']
    assert 'rows' in await response.json()


@pytest.mark.asyncio
async def test_a_body_that_fails_validation_is_a_422_with_no_body(dashboard, monkeypatch):
    def bad():
        raise server.telemetry_catalog.CatalogError('bad field')
    monkeypatch.setattr(server.push_body, 'next_push', lambda meter=None: bad())
    response = await dashboard.get('/api/telemetry/preview')
    assert response.status == 422 and 'bad field' in (await response.json())['error']


def test_show_filters_one_day_and_hides_the_view_fields(monkeypatch, capsys):
    body = {'schema': 1, 'install': {}, 'rows': [{'day': '2026-12-24', 'closed': True}, {'day': '2026-12-25', 'closed': False}],
            'consent': {'enabled': False}, 'dev': False}
    monkeypatch.setattr(cli, 'request', lambda path: body)
    args = type('A', (), {'action': 'show', 'day': '2026-12-24', 'out': None})()
    assert cli.run_telemetry(args) is None
    shown = json.loads(capsys.readouterr().out)
    assert [r['day'] for r in shown['rows']] == ['2026-12-24'] and 'consent' not in shown and 'dev' not in shown


def test_export_writes_the_file_and_status_counts_waiting_days(monkeypatch, tmp_path, capsys):
    body = {'schema': 1, 'install': {}, 'rows': [{'day': 'a', 'closed': True}, {'day': 'b', 'closed': False}]}
    monkeypatch.setattr(cli, 'request', lambda path: body)
    out = tmp_path / 'out.json'
    cli.run_telemetry(type('A', (), {'action': 'export', 'day': None, 'out': str(out)})())
    assert json.loads(out.read_text())['rows'] == body['rows']
    assert cli.days_waiting() == 1
    monkeypatch.setattr(cli, 'request', lambda path: (_ for _ in ()).throw(RuntimeError('down')))
    assert cli.days_waiting() is None


@pytest.mark.asyncio
async def test_status_and_show_survive_a_gateway_without_the_route(tmp_path, short_dir, monkeypatch, capsys):
    """A CLI newer than its gateway: the route answers 404 text, status leaves the line out and show says why."""
    from aiohttp import web
    monkeypatch.setenv('DEVBOX_SOCKET', os.path.join(short_dir, 'old.sock'))
    runner = web.AppRunner(web.Application())  # no routes: every path is a plain-text 404
    await runner.setup()
    await web.UnixSite(runner, os.path.join(short_dir, 'old.sock')).start()
    try:
        assert await asyncio.to_thread(cli.days_waiting) is None
        code = await asyncio.to_thread(cli.run_telemetry, type('A', (), {'action': 'show', 'day': None, 'out': None})())
    finally:
        await runner.cleanup()
    assert code == 1 and 'older than this CLI' in capsys.readouterr().err
