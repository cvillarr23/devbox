"""Fixtures shared across the unit-test packages."""
from unittest.mock import AsyncMock

import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer

from devbox.gateway import server
from devbox.runtime import runtime


@pytest_asyncio.fixture
async def dashboard(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    rt = runtime.Runtime()
    rt.sessions['one'] = {'name': 'one', 'uid': 'e' * 32, 'port': 7697, 'connection': 'stopped',
                          'environment': 'local', 'target': {'type': 'local'},
                          'cwd': str(tmp_path), 'started_at': 123}
    rt.ensure = AsyncMock(side_effect=AssertionError('Listing must not start a terminal'))
    rt.save()
    app = server.create_app(rt)
    async with TestClient(TestServer(app), headers={'Authorization': 'Bearer ' + app['token']}) as client:
        yield client, rt
