"""GET /api/info: what a native client reads to learn what this gateway supports."""
import time

import pytest

from devbox.install import release


@pytest.mark.asyncio
async def test_info_says_what_the_gateway_supports(dashboard, monkeypatch):
    client, rt = dashboard
    monkeypatch.setenv('DEVBOX_PUBLIC_URL', 'https://devbox.example.com/')
    monkeypatch.setattr(rt.browser, 'status', lambda: {'running': False, 'available': False})
    before = time.time()
    response = await client.get('/api/info')
    assert response.status == 200
    info = await response.json()
    assert before <= info.pop('server_time') <= time.time()
    assert info == {'version': release.version(), 'features': ['events-stream', 'answer', 'input', 'messages', 'links', 'ports', 'terminal-viewers', 'view-only-terminals', 'uploads', 'terminal-uid'],
                    'auth_mode': 'token', 'user_actions': 'all', 'token_port': False,
                    'public_url': 'https://devbox.example.com'}


@pytest.mark.asyncio
async def test_browser_is_a_feature_only_where_the_panel_can_run(dashboard, monkeypatch):
    client, rt = dashboard
    monkeypatch.setattr(rt.browser, 'status', lambda: {'running': False, 'available': True})
    assert 'browser' in (await (await client.get('/api/info')).json())['features']


@pytest.mark.asyncio
async def test_info_agrees_with_settings_about(dashboard):
    client, _ = dashboard
    info = await (await client.get('/api/info')).json()
    about = await (await client.get('/api/settings/about')).json()
    shared = ('version', 'auth_mode', 'user_actions', 'token_port')
    assert {k: info[k] for k in shared} == {k: about[k] for k in shared}


@pytest.mark.asyncio
async def test_info_needs_the_access_token(dashboard):
    client, _ = dashboard
    response = await client.get('/api/info', headers={'Authorization': ''})
    assert response.status == 401
