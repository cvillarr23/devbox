"""GET /api/harnesses and Pi's model list through the provider API."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from aiohttp.test_utils import TestClient, TestServer

from devbox.agents import pi_install
from devbox.gateway import server
from devbox.install import release
from devbox.runtime import provider_models, runtime
from devbox.store import providers


@pytest_asyncio.fixture
async def client(tmp_path, monkeypatch):
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path / 'state'))
    monkeypatch.setenv('DEVBOX_CONFIG', str(tmp_path / 'config.toml'))
    monkeypatch.setenv('DEVBOX_ENVIRONMENTS', str(tmp_path / 'environments.yaml'))
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    (tmp_path / 'home').mkdir()
    rt = runtime.Runtime()
    rt.targets['box'] = {'type': 'ssh', 'host': 'box.example.com'}
    app = server.create_app(rt)
    async with TestClient(TestServer(app), headers={'Authorization': 'Bearer ' + app['token']}) as test:
        yield test, rt


def pi_state(problem='', supported=True):
    return {'installed': not problem, 'executable': '/bin/pi', 'version': '1.12.0', 'supported': supported,
            'extension': '/app/devbox/agents/pi_extension.js', 'extension_version': 1,
            'problem': problem}


@pytest.mark.asyncio
async def test_harnesses_lists_the_registry_and_local_pi_state(client, monkeypatch):
    test, _ = client
    monkeypatch.setattr(server.pi_install, 'check', lambda env=None: pi_state())
    response = await test.get('/api/harnesses?environment=local')
    data = await response.json()
    assert response.status == 200 and data['environment'] == 'local'
    rows = {row['id']: row for row in data['harnesses']}
    assert list(rows) == ['claude', 'codex', 'pi']
    assert rows['claude']['default'] is True and rows['claude']['available'] is True
    assert rows['pi']['available'] is True and rows['pi']['problem'] == ''
    assert rows['pi']['efforts'][0] == 'off' and rows['pi']['provider_in_request'] is False

    monkeypatch.setattr(server.pi_install, 'check', lambda env=None: pi_state('Pi 1.11.0 is older than 1.12.0', False))
    rows = {row['id']: row for row in (await (await test.get('/api/harnesses?environment=local')).json())['harnesses']}
    assert rows['pi']['available'] is False and 'older than 1.12.0' in rows['pi']['problem']
    assert rows['claude']['available'] is True and rows['codex']['available'] is True


@pytest.mark.asyncio
async def test_harnesses_checks_the_remote_helper_bound_to_the_environment(client):
    test, rt = client
    response = await test.get('/api/harnesses?environment=box')
    rows = {row['id']: row for row in (await response.json())['harnesses']}
    assert rows['pi']['available'] is False and 'Connect to box to start Pi there' in rows['pi']['problem']

    rt.sessions['kid'] = {'name': 'kid', 'uid': 'k' * 32, 'port': 7698, 'connection': 'connected',
                          'environment': 'box', 'target': {'type': 'ssh', 'host': 'box.example.com'},
                          'cwd': '/repo', 'started_at': 1}
    rt.remotes['kid'] = SimpleNamespace(features=frozenset(release.FEATURES), pi_extension=pi_install.EXTENSION_VERSION,
                                        pi_bridge=pi_install.BRIDGE_VERSION)
    rows = {row['id']: row for row in (await (await test.get('/api/harnesses?environment=box')).json())['harnesses']}
    assert rows['pi']['available'] is True and rows['pi']['problem'] == ''

    rt.remotes['kid'] = SimpleNamespace(features=frozenset(), pi_extension=None, pi_bridge=None)
    rows = {row['id']: row for row in (await (await test.get('/api/harnesses?environment=box')).json())['harnesses']}
    assert rows['pi']['available'] is False and 'cannot start Pi' in rows['pi']['problem']

    rt.remotes['kid'] = SimpleNamespace(features=frozenset(release.FEATURES), pi_extension=99,
                                        pi_bridge=pi_install.BRIDGE_VERSION)
    rows = {row['id']: row for row in (await (await test.get('/api/harnesses?environment=box')).json())['harnesses']}
    assert rows['pi']['available'] is False and 'older Pi bridge' in rows['pi']['problem']


@pytest.mark.asyncio
async def test_harnesses_rejects_an_unknown_environment(client):
    test, _ = client
    assert (await test.get('/api/harnesses?environment=nowhere')).status == 404


@pytest.mark.asyncio
async def test_pi_model_list_uses_runtime_pi_models_for_agent_pi(client, monkeypatch):
    test, rt = client
    rt.list_pi_models = AsyncMock(return_value={'models': [{'id': 'openrouter/x', 'context': 200000}],
                                                'billing': 'per_token', 'source': 'pi'})
    response = await test.get('/api/providers/pi/models?agent=pi&environment=local')
    assert response.status == 200
    assert (await response.json())['models'] == [{'id': 'openrouter/x', 'context': 200000}]
    rt.list_pi_models.assert_awaited_once_with('local')


@pytest.mark.asyncio
@pytest.mark.parametrize('error', [runtime.HelperTooOld('helper too old'), runtime.TargetOffline('target offline'),
                                   RuntimeError('boom'), ValueError('bad config')])
async def test_pi_model_list_failures_are_free_text_errors(client, error):
    test, rt = client
    rt.list_pi_models = AsyncMock(side_effect=error)
    response = await test.get('/api/providers/pi/models?agent=pi')
    data = await response.json()
    assert response.status == 200 and data['free_text'] is True and str(error) in data['error']
    assert data['models'] == [] and data['source'] == 'pi'


@pytest.mark.asyncio
async def test_a_devbox_provider_named_pi_still_works_for_claude_and_codex(client, monkeypatch):
    test, rt = client
    providers.save('pi', {'anthropic_url': 'https://pi.example.com/anthropic', 'key': 'none'})
    rt.list_pi_models = AsyncMock(side_effect=AssertionError('must not read Pi config'))
    listing = AsyncMock(return_value={'models': [], 'billing': 'none', 'source': '', 'free_text': False})
    monkeypatch.setattr(server.provider_models, 'list_models', listing)
    response = await test.get('/api/providers/pi/models?agent=codex')
    assert response.status == 200
    listing.assert_awaited()
    assert listing.await_args.args[0] == 'pi'
    assert rt.list_pi_models.await_count == 0


@pytest.mark.asyncio
async def test_an_unknown_provider_named_pi_without_agent_pi_is_still_404(client):
    test, _ = client
    response = await test.get('/api/providers/pi/models?agent=claude')
    assert response.status == 404
