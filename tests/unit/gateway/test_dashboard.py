"""Host dashboard regressions adapted to the standalone HTTP gateway."""
import json
import re
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.gateway import server


@pytest.mark.asyncio
async def test_pages_and_shared_modules(dashboard):
    client, _ = dashboard
    for route, expected in [('/', 'pages/home.js'), ('/view/one', 'pages/view.js'),
                            ('/static/ui/session/cards-model.js', 'export {arrange'),
                            ('/static/ui/terminal/client-mode.js', 'export {resolveMode}')]:
        response = await client.get(route)
        assert response.status == 200
        assert expected in await response.text()
    assert (await client.get('/view/unknown')).status == 404


@pytest.mark.asyncio
async def test_static_modules_revalidate_so_an_upgrade_is_never_served_stale(dashboard):
    client, _ = dashboard
    response = await client.get('/static/ui/session/cards-model.js')
    assert response.headers['Cache-Control'] == 'no-cache'
    again = await client.get('/static/ui/session/cards-model.js', headers={'If-Modified-Since': response.headers['Last-Modified']})
    assert again.status == 304


@pytest.mark.asyncio
async def test_pages_load_static_modules_under_the_release_tag(dashboard):
    client, _ = dashboard
    tagged = f'/static/v-{server.ASSET_TAG}/'
    for route in ['/', '/view/one']:
        body = await (await client.get(route)).text()
        assert tagged in body
        assert body.count('/static/') == body.count(tagged)
    response = await client.get(tagged + 'ui/session/cards-model.js')
    assert response.status == 200
    assert 'export {arrange' in await response.text()
    assert (await client.get('/static/v-old/../../server.py')).status == 404


@pytest.mark.asyncio
async def test_old_flat_static_paths_redirect_to_the_moved_files(dashboard):
    """A page opened before web/pages/, web/legacy/ and the pages/ and ui/ subfolders existed still loads scripts by their
    old paths (PM view loads workspace-model, membership, home-model and widget-host lazily, view.js loads
    session-actions), with its old tag or none."""
    client, _ = dashboard
    for old, location in [('v-old/workspace-model.js', '/static/v-old/ui/session/workspace-model.js'),
                          ('v-old/legacy/workspace-model.js', '/static/v-old/ui/session/workspace-model.js'),
                          ('legacy/session-cards.js', '/static/ui/session/cards-model.js'),
                          ('v-old/legacy/browser-panel.js', '/static/v-old/ui/terminal/browser-panel.js'),
                          ('usage-chip.js', '/static/ui/session/usage-model.js'),
                          ('membership.js', '/static/ui/session/membership.js'),
                          ('legacy/report-dialog.js', '/static/ui/app/report-dialog.js'),
                          ('v-old/home-model.js', '/static/v-old/ui/session/home-model.js'),
                          ('v-old/widget-host.js', '/static/v-old/pages/widget-host.js'),
                          ('v-old/ui/session-actions.js', '/static/v-old/ui/session/session-actions.js'),
                          ('ui/tokens.css', '/static/ui/theme/tokens.css'),
                          ('v-old/settings.js', '/static/v-old/pages/settings/settings.js'),
                          ('pages/settings-updates.js', '/static/pages/settings/settings-updates.js')]:
        # A redirect that keeps the tag, so a module lands in its new directory and its relative imports resolve.
        redirect = await client.get('/static/' + old, allow_redirects=False)
        assert (redirect.status, redirect.headers['Location']) == (302, location), old
        response = await client.get('/static/' + old)
        assert response.status == 200, old
        assert await response.read() == (server.WEB / location.removeprefix('/static/').removeprefix('v-old/')).read_bytes()
    assert (await client.get('/static/v-old/pages/../../server.py')).status == 404


@pytest.mark.asyncio
async def test_component_catalog_loads_modules_through_the_tagged_import_map(dashboard):
    client, _ = dashboard
    tagged = f'/static/v-{server.ASSET_TAG}/'
    body = await (await client.get('/dev/components')).text()
    assert '<script type="importmap">' in body
    assert f'"preact": "{tagged}vendor/preact/preact.module.js"' in body
    assert server.IMPORT_MAP_MARKER not in body
    assert body.count('/static/') == body.count(tagged)
    for path in ['ui/index.js', 'vendor/preact/htm.module.js', 'vendor/fonts/ibm-plex-sans-latin-wght-normal.woff2']:
        assert (await client.get(tagged + path)).status == 200


@pytest.mark.asyncio
async def test_session_view_loads_the_widget_host_through_the_tagged_import_map(dashboard):
    client, _ = dashboard
    tagged = f'/static/v-{server.ASSET_TAG}/'
    body = await (await client.get('/view/one')).text()
    assert '<script type="importmap">' in body
    assert server.IMPORT_MAP_MARKER not in body
    assert f'<script type="module" src="{tagged}pages/view.js"></script>' in body
    assert "import(ASSET + 'pages/widget-host.js')" in (await (await client.get(tagged + 'pages/view.js')).text())
    assert (await client.get(tagged + 'pages/widget-host.js')).status == 200


@pytest.mark.asyncio
async def test_graph_page_loads_dagre_through_the_tagged_import_map(dashboard):
    client, _ = dashboard
    tagged = f'/static/v-{server.ASSET_TAG}/'
    body = await (await client.get('/graph')).text()
    assert f'"dagre": "{tagged}vendor/dagre/dagre.module.js"' in body
    assert server.IMPORT_MAP_MARKER not in body and '__DEVBOX_CONFIG__' not in body
    assert body.count('/static/') == body.count(tagged)
    for path in ['pages/graph/graph.js', 'ui/session/graph.js', 'ui/session/graph-model.js', 'vendor/dagre/dagre.module.js']:
        assert (await client.get(tagged + path)).status == 200
    assert (await client.get('/graph', headers={'Authorization': ''}, allow_redirects=False)).status in (302, 401)


@pytest.mark.asyncio
async def test_component_catalog_needs_a_login(dashboard):
    client, _ = dashboard
    response = await client.get('/dev/components', headers={'Authorization': ''}, allow_redirects=False)
    assert response.status in (302, 401)


@pytest.mark.asyncio
async def test_mobile_uses_registered_backend(dashboard):
    client, _ = dashboard
    bare = await client.get('/mobile/one?backend=https://example.com', allow_redirects=False)
    assert bare.status == 302 and bare.headers['Location'].endswith('&uid=' + 'e' * 32)  # so a reload stays put
    response = await client.get(bare.headers['Location'])
    assert response.status == 200
    assert response.headers['Cache-Control'] == 'no-store'
    assert response.content_type == 'text/html'
    body = await response.text()
    assert '<meta name="devbox-terminal-base" content="/s/%s">' % ('e' * 32) in body
    assert 'https://example.com' not in body
    for name in ('unknown', '%3Cscript%3E'):
        assert (await client.get('/mobile/' + name)).status == 404


@pytest.mark.asyncio
async def test_a_reloaded_mobile_page_never_moves_to_another_session(dashboard):
    client, rt = dashboard
    for name in ('one', 'gone'):  # the name has another session now, or none
        reply = await client.get(f'/mobile/{name}?uid=' + 'd' * 32, allow_redirects=False)
        assert reply.status == 410 and 'This session has ended or was replaced.' in await reply.text()


@pytest.mark.asyncio
async def test_missing_mobile_bundle_offers_desktop_recovery(dashboard, tmp_path, monkeypatch):
    client, _ = dashboard
    monkeypatch.setattr(server, 'WEB', tmp_path)
    response = await client.get('/mobile/one')
    assert response.status == 503
    assert response.headers['Cache-Control'] == 'no-store'
    assert 'Select Desktop' in await response.text()


@pytest.mark.asyncio
async def test_listing_is_read_only_and_includes_card_details(dashboard, tmp_path):
    client, rt = dashboard
    before = rt.path.read_bytes()
    for route in ('/api/sessions', '/api/sessions/one'):
        response = await client.get(route)
        assert response.status == 200
        data = await response.json()
        entry = data[0] if isinstance(data, list) else data
        assert entry['name'] == 'one'
        assert entry['port'] == 7697
        assert entry['started_at'] == 123
        assert entry['folders'] == [str(tmp_path)]
        assert entry['repositories'] == []
        assert entry['agent_names'] == []
        assert entry['last_activity_at'] is None
        assert entry['todo'] == {'done': 0, 'total': 0}
        assert entry['blockers'] == 0
        assert entry['ci_wait'] is None
    rt.ensure.assert_not_called()
    assert rt.children == {}
    assert rt.path.read_bytes() == before


@pytest.mark.asyncio
async def test_view_offers_reconnect_and_proxy_text_avoids_dashboard(dashboard):
    client, _ = dashboard
    body = await (await client.get('/view/one')).text()
    assert 'id="reconnect-btn"' in body
    assert 'reconnect from the dashboard' not in body
    assert 'autoReconnect' in (await (await client.get('/static/widgets/20-settings.js')).text())
    response = await client.get('/s/%s/' % ('e' * 32))
    assert response.status == 503
    text = await response.text()
    assert 'dashboard' not in text
    assert 'Reconnect it from its page' in text


@pytest.mark.asyncio
async def test_report_preview_returns_the_redacted_body_and_link(dashboard, monkeypatch):
    client, _ = dashboard
    from devbox.store import events
    from devbox.redact import redact
    monkeypatch.setenv('DEVBOX_IMAGE', 'ghcr.io/x:sk-' + 'ant-api03-SECRETSECRET')
    events.append('one', 'user_action', action='merge', result='failed:boom ada@corp.com')
    response = await client.post('/api/report', json={'sections': ['version', 'sessions', 'errors', 'bogus'], 'title': 'it broke'},
                                 headers={'Origin': f'http://{client.host}:{client.port}'})
    data = await response.json()
    assert response.status == 200 and data['selected'] == ['version', 'sessions', 'errors']
    assert 'SECRETSECRET' not in data['body'] and 'ada@corp.com' not in data['body']
    assert 'session-1' in data['body'] and 'failed:boom' in data['body'] and 'one agent' not in data['body']
    assert data['url'].startswith('https://github.com/cvillarr23/devbox/issues/new?template=bug_report.yml&title=it+broke')
    assert redact(data['body']) == data['body'] and data['full'] is None


@pytest.mark.asyncio
async def test_report_preview_for_one_session_and_guards(dashboard):
    client, _ = dashboard
    origin = {'Origin': f'http://{client.host}:{client.port}'}
    data = await (await client.post('/api/report', json={'sections': ['sessions'], 'session': 'one', 'names': True},
                                    headers=origin)).json()
    assert 'one agent' in data['body']
    assert (await client.post('/api/report', json={'session': 'nope'}, headers=origin)).status == 400
    assert (await client.post('/api/report', json={})).status == 403


@pytest.mark.asyncio
async def test_reconnect_of_a_connected_session_needs_force(dashboard):
    """The dashboard's Restart sends force; a plain reconnect still refuses a connected session."""
    client, rt = dashboard
    rt.sessions['one']['connection'] = 'connected'
    rt.targets['local'] = {'type': 'local'}
    rt.cancel_restore = lambda name: None
    rt.disconnect = AsyncMock()
    rt.ensure = AsyncMock()
    refused = await client.post('/api/sessions/one/reconnect', json={})
    assert refused.status == 400
    rt.disconnect.assert_not_called()
    forced = await client.post('/api/sessions/one/reconnect', json={'force': True})
    assert forced.status == 200
    rt.disconnect.assert_awaited_once_with('one')
    rt.ensure.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_failed_reconnect_does_not_cancel_the_automatic_restore(dashboard):
    """The view page reconnects by itself while restore is waiting for the workers pod. If that reconnect
    fails, the restore task must keep retrying instead of leaving the session disconnected for good."""
    import asyncio
    client, rt = dashboard
    rt.targets['local'] = {'type': 'local'}
    rt.disconnect = AsyncMock()
    rt.ensure = AsyncMock(side_effect=RuntimeError('pod not ready'))

    async def waiting():
        await asyncio.sleep(3600)
    task = asyncio.create_task(waiting())
    rt._restore_tasks['one'] = task
    rt.sessions['one']['restore_pending'] = True
    try:
        response = await client.post('/api/sessions/one/reconnect', json={})
        assert response.status >= 400
        assert rt._restore_tasks.get('one') is task and not task.done()
        assert rt.sessions['one'].get('restore_pending')
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_forced_reconnect_refuses_a_retargeted_environment(dashboard):
    """Restart must not move a session recorded on one host to the host its environment now names."""
    client, rt = dashboard
    rt.sessions['one']['connection'] = 'connected'
    rt.targets['local'] = {'type': 'ssh', 'host': 'b'}
    rt.sessions['one']['target'] = {'type': 'ssh', 'host': 'a'}
    rt.disconnect = AsyncMock()
    response = await client.post('/api/sessions/one/reconnect', json={'force': True})
    assert response.status == 400
    rt.disconnect.assert_not_called()


class _FakeUpstream:
    def __init__(self, html):
        self.html, self.status, self.headers = html, 200, {'Content-Type': 'text/html'}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def read(self):
        return self.html.encode()


@pytest.mark.asyncio
async def test_terminal_page_opened_as_a_tab_takes_the_typing_lease():
    """The dashboard's Terminal link opens /s/N/ with no view page around it, so the page itself listens."""
    from types import SimpleNamespace
    entry = {'port': 7697}
    client = SimpleNamespace(get=lambda url, **_: _FakeUpstream('<html><head><title>t</title></head><body></body></html>'))
    rt = SimpleNamespace(sessions={'one': entry}, terminal_base=lambda name: '/s/7-abc')
    request = SimpleNamespace(path='/s/7/', method='GET', headers={'Sec-Fetch-Dest': 'document'}, match_info={'path': ''},
                              app={'runtime': rt, 'client': client})
    assert server._is_terminal_page(request)
    response = await server._terminal_page(request, entry, 7697)
    assert 'ui/terminal/typing-lease.js' in response.text and 'create({holder: ' in response.text and '.watchSelf("one")' in response.text
    assert 'ui/terminal/terminal-copy.js' in response.text
    assert response.text.index('typing-lease.js') < response.text.index('</head>')
    assert response.text.index('terminal-copy.js') < response.text.index('</head>')
    framed = SimpleNamespace(path='/s/7/', method='GET', headers={'Sec-Fetch-Dest': 'iframe'})
    assert not server._is_terminal_page(framed)
    plain_http = SimpleNamespace(path='/s/7/', method='GET', headers={})  # browsers send no Sec-Fetch-Dest off localhost over http
    assert server._is_terminal_page(plain_http)
    assert 'window.top === window' in response.text


PAGES = ['/', '/graph', '/history', '/stats', '/settings', '/dev/components', '/view/one']


@pytest.mark.asyncio
@pytest.mark.parametrize('path', PAGES)
async def test_pages_carry_a_csp_that_allows_only_hashed_inline_script(dashboard, path):
    client, _ = dashboard
    response = await client.get(path)
    body = await response.text()
    csp = response.headers['Content-Security-Policy']
    script_src = next(d for d in csp.split('; ') if d.startswith('script-src'))
    assert "'sha256-" in script_src and "'unsafe-inline'" not in script_src and "'unsafe-eval'" not in csp
    assert "default-src 'none'" in csp and "object-src 'none'" in csp
    # The only inline script left is the import map, and its hash is the policy's.
    inline = [m for m in server._INLINE_SCRIPT.finditer(body) if 'src=' not in m['attrs']]
    assert [m['attrs'] for m in inline] == [' type="importmap"']
    assert ' style="' not in body
    style_src = next(d for d in csp.split('; ') if d.startswith('style-src'))
    assert "'unsafe-inline'" not in style_src
    assert next(iter(server._inline_hashes(server._INLINE_SCRIPT, body))) in csp


@pytest.mark.asyncio
async def test_page_config_script_carries_the_config_the_pages_read(dashboard):
    client, _ = dashboard
    body = await (await client.get('/page-config.js')).text()
    assert body.startswith('window.DEVBOX_CONFIG={') and 'window.devboxAppearance=' in body


def test_csp_hashes_the_inline_script_of_a_gzipped_proxied_page():
    import gzip
    page = '<html><script>run()</script></html>'
    response = web.Response(body=gzip.compress(page.encode()), content_type='text/html', headers={'Content-Encoding': 'gzip'})
    server._add_csp(response)
    assert next(iter(server._inline_hashes(server._INLINE_SCRIPT, page))) in response.headers['Content-Security-Policy']


@pytest.mark.asyncio
async def test_static_html_pages_carry_the_csp(dashboard):
    client, _ = dashboard
    static_html = await client.get('/static/vendor/driftty/index.html')
    assert static_html.status == 200
    assert "script-src 'self' 'wasm-unsafe-eval' 'sha256-" in static_html.headers['Content-Security-Policy']
    assert "font-src 'self' data:" in server.CSP_BASE


def test_csp_allows_a_page_style_block_by_its_content_hash_only():
    import base64
    import hashlib
    digest = base64.b64encode(hashlib.sha256(b'a{color:red}').digest()).decode()
    csp = server._csp('<style>a{color:red}</style><div style="x:y"></div>')
    style_src = next(d for d in csp.split('; ') if d.startswith('style-src'))
    assert style_src == f"style-src 'self' 'sha256-{digest}'"


class _Request:
    def __init__(self, path):
        self.path = path


@pytest.mark.parametrize('path, inline_styles', [
    ('/', False), ('/view/one', False), ('/static/pages/view.html', False),
    ('/s/3/', True), ('/mobile/one', True), ('/browser/vnc.html', True),
    ('/static/vendor/driftty/index.html', True), (f'/static/v-{"ab12"}/vendor/driftty/index.html', True),
])
def test_only_terminal_pages_keep_inline_styles(path, inline_styles):
    response = web.Response(text='<script>run()</script><style>a{}</style>', content_type='text/html')
    server._add_csp(response, _Request(path))
    csp = response.headers['Content-Security-Policy']
    style_src = next(d for d in csp.split('; ') if d.startswith('style-src'))
    assert ("'unsafe-inline'" in style_src) is inline_styles
    assert "script-src 'self' 'wasm-unsafe-eval' 'sha256-" in csp and "'unsafe-inline'" not in csp.split('style-src')[0]


@pytest.mark.asyncio
async def test_terminal_static_page_keeps_inline_styles_over_http_tagged_or_not(dashboard):
    client, _ = dashboard
    for prefix in ('/static/', f'/static/v-{server.ASSET_TAG}/'):
        response = await client.get(prefix + 'vendor/driftty/index.html')
        assert response.status == 200
        assert "style-src 'self' 'unsafe-inline'" in response.headers['Content-Security-Policy']


def _gzipped_page(script):
    import gzip
    return web.Response(body=gzip.compress(f'<script>{script}</script>'.encode()), content_type='text/html',
                        headers={'Content-Encoding': 'gzip'})


def test_csp_of_an_unchanged_page_is_computed_once(monkeypatch):
    server._csp_cache.clear()
    calls = []
    real = server._csp
    monkeypatch.setattr(server, '_csp', lambda html, terminal=False: calls.append(terminal) or real(html, terminal))
    first, second = _gzipped_page('run()'), _gzipped_page('run()')
    server._add_csp(first)
    server._add_csp(second)
    assert len(calls) == 1
    assert first.headers['Content-Security-Policy'] == second.headers['Content-Security-Policy']


def test_csp_cache_separates_other_pages_and_terminal_pages(monkeypatch):
    server._csp_cache.clear()
    plain = _gzipped_page('run()')
    server._add_csp(plain)
    other = _gzipped_page('other()')
    server._add_csp(other)
    terminal = _gzipped_page('run()')
    server._add_csp(terminal, _Request('/s/1/'))
    assert plain.headers['Content-Security-Policy'] != other.headers['Content-Security-Policy']
    assert "'unsafe-inline'" in terminal.headers['Content-Security-Policy']
    assert "'unsafe-inline'" not in plain.headers['Content-Security-Policy']


def test_csp_cache_stays_bounded():
    server._csp_cache.clear()
    for n in range(server._CSP_CACHE_SIZE + 5):
        server._add_csp(web.Response(text=f'<script>run({n})</script>', content_type='text/html'))
    assert len(server._csp_cache) == server._CSP_CACHE_SIZE


@pytest.mark.asyncio
async def test_base_css_is_served_as_one_stylesheet_of_its_parts(dashboard):
    client, _ = dashboard
    theme = server.WEB / 'ui/theme'
    names = re.findall(r'^@import url\("(parts/[\w-]+\.css)"\);$', (theme / 'base.css').read_text(), re.MULTILINE)
    assert names and sorted(names) == sorted(f'parts/{path.name}' for path in (theme / 'parts').glob('*.css'))
    joined = '\n'.join((theme / name).read_text() for name in names)
    # A relative url() would resolve against theme/ in the joined file and theme/parts/ through an @import.
    assert not re.findall(r'url\(\s*["\']?(?!data:)', joined)
    for route in ['/static/ui/theme/base.css', f'/static/v-{server.ASSET_TAG}/ui/theme/base.css', '/static/ui/base.css']:
        response = await client.get(route)
        assert (response.status, response.content_type) == (200, 'text/css'), route
        assert response.headers['Cache-Control'] == 'no-cache'
        assert await response.text() == joined, route
    again = await client.get('/static/ui/theme/base.css', headers={'If-None-Match': response.headers['ETag']})
    assert again.status == 304


@pytest.mark.asyncio
async def test_themes_css_serves_the_theme_files_and_revalidates(dashboard):
    client, _ = dashboard
    response = await client.get('/themes.css')
    body = await response.text()
    assert response.content_type == 'text/css'
    assert ':root[data-theme="grove"]' in body and ':root[data-theme="hc"]' in body and 'Figtree' in body
    assert (await client.get('/themes.css', headers={'If-None-Match': response.headers['ETag']})).status == 304


@pytest.mark.asyncio
async def test_page_config_lists_the_themes_with_the_contrast_fallback(dashboard):
    client, _ = dashboard
    body = await (await client.get('/page-config.js')).text()
    listed = json.loads(body.split('window.devboxThemes=')[1].rstrip(';'))
    assert [t['id'] for t in listed] == ['graphite', 'grove', 'hc']
    assert listed[0]['contrastFallback'] == 'hc'


@pytest.mark.asyncio
async def test_a_dropped_in_theme_and_its_font_are_served(dashboard, tmp_path, monkeypatch):
    client, _ = dashboard
    folder = tmp_path / 'state/themes'
    (folder / 'fonts').mkdir(parents=True)
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(folder.parent))
    (folder / 'fonts/aa.woff2').write_bytes(b'font')
    (folder / 'themes.json').write_text('{"themes": [{"id": "sunset", "label": "Sunset", "modes": ["light"]}]}')
    (folder / 'sunset.css').write_text('@font-face{font-family:"Aa";src:url("fonts/aa.woff2")}'
                                       ':root[data-theme="sunset"]{--bg:#fff;--font-sans:"Aa",sans-serif}')
    css = await (await client.get('/themes.css')).text()
    assert '/static/user-themes/fonts/aa.woff2' in css
    config = await (await client.get('/page-config.js')).text()
    assert '"custom": true' in config
    font = await client.get('/static/user-themes/fonts/aa.woff2')
    assert (font.status, await font.read()) == (200, b'font')
    assert (await client.get('/static/user-themes/fonts/..%2Fthemes.json')).status == 404
    assert (await client.get('/static/user-themes/fonts/missing.woff2')).status == 404


@pytest.mark.asyncio
async def test_history_lists_ended_sessions_grouped_by_epic_and_names_a_live_pm(dashboard):
    import time
    from devbox.store import devbox_store as store
    from devbox.store import history
    client, rt = dashboard
    pm_uid = store.ensure_uid('one', create=True)
    now = time.time()
    epic = {'provider': 'github', 'key': 'acme/x#1', 'title': 'Epic'}
    for name, ago in (('kid-a', 3600), ('kid-b', 40 * 86400)):
        history.record(history.entry('%s-%d' % (name, int((now - ago) * 1e9)), name, {'uid': name, 'parent_uid': pm_uid},
                                     {'provider': 'github', 'key': 'acme/x#2', 'parent': epic}, [], False, now - ago - 60, now - ago))
    response = await client.get('/api/history')
    assert response.status == 200 and response.headers['Cache-Control'] == 'no-store'
    body = await response.json()
    [group] = body['epics']
    assert (body['range'], body['total'], group['epic']['key']) == ('7d', 1, 'acme/x#1')
    assert group['pms'][0]['pm'] == {'uid': pm_uid, 'name': 'one', 'live': True}
    assert [s['name'] for s in group['pms'][0]['sessions']] == ['kid-a']
    assert (await (await client.get('/api/history?range=all&q=KID-B')).json())['total'] == 1
    assert (await (await client.get('/api/history?range=all&epic=acme/x%231')).json())['total'] == 2
    assert (await client.get('/api/history?range=1y')).status == 400
    assert (await client.get('/api/history?q=' + 'x' * 300)).status == 400
