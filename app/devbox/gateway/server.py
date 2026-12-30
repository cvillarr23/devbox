#!/usr/bin/env python3
"""Same-origin HTTP/WebSocket gateway for a single-user devbox."""
import asyncio
import base64
import contextlib
import gzip
import hashlib
import html
import json
import mimetypes
import os
import re
import secrets
import shutil
import signal
import tempfile
import time
import zlib
from collections import OrderedDict
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp
from aiohttp import web
from yarl import URL
from devbox.gateway import access_auth
from devbox.gateway import previews
from devbox.ci import github_health
from devbox.secrets import auth_relay
from devbox.secrets import bao_login
from devbox.secrets import gh_login
from devbox.secrets import gh_targets
from devbox.secrets import key_ref
from devbox.secrets import keychain
from devbox.install import bootstrap
from devbox.store import devbox_store as store
from devbox.store import environments
from devbox.store import events
from devbox.store import history
from devbox.store import message_edges
from devbox.store import providers
from devbox.messaging import message_router
from devbox.messaging import messages
from devbox.install import diagnostics
from devbox.agents import prompt_answer
from devbox.install import release
from devbox.install import report
from devbox.secrets import secrets_config
from devbox.agents import git_status
from devbox.agents import session_details
from devbox.store import settings_registry
from devbox.store import stats
from devbox.store import stats_collector
from devbox.store import stats_export
from devbox.store import stats_pairing
from devbox.store import push_body, telemetry_catalog
from devbox.runtime import spawn as child_session
from devbox.runtime import provider_models
from devbox.agents import harnesses, pi_install
from devbox.runtime import provider_spend
from devbox.runtime import stats_push as pusher  # server.stats_push is the collector's route
from devbox.runtime import status_hub
from devbox.runtime import uploads
from devbox.gateway import viewers as terminal_viewers
from devbox.gateway.terminal_relay import MAX_MESSAGE, TerminalRelay
from devbox.store import stylesheet, themes, work_items
from devbox.install import updates
from devbox.install import dotfiles
from devbox.widgets import widgets
from devbox.runtime.runtime import HelperTooOld, Refused, Runtime, TargetOffline, _same_target, pi_helper_problem
from devbox.paths import APP_ROOT

ROOT = APP_ROOT
WEB = ROOT / 'web'


def _asset_tag():
    """Changes whenever a shipped web file does, so an upgrade gets new static URLs."""
    digest = hashlib.sha1()
    for path in sorted(WEB.rglob('*')):
        if path.is_file():
            stat = path.stat()
            digest.update(f'{path.relative_to(WEB)}:{stat.st_size}:{stat.st_mtime_ns}\n'.encode())
    return digest.hexdigest()[:12]


# Pages are no-store; their /static/ URLs carry this tag, so neither the browser nor a CDN in
# front (Cloudflare caches .js by default) can serve a previous release's module.
ASSET_TAG = _asset_tag()
# Older Pythons and some hosts' mime.types don't know woff2; the vendored UI fonts need it.
mimetypes.add_type('font/woff2', '.woff2')
COOKIE = 'devbox_session'
PUSH_PATH = '/api/stats/push'
EXPORT_PATH = '/api/stats/export'


@web.middleware
async def client_counts(request, handler):
    """Count a call from the CLI or the MCP server once it has its response: cli.command, or mcp.tool with
    its result. Outside `boundary`, so it sees the status of a response `boundary` built from an exception."""
    try:
        response = await handler(request)
    except web.HTTPException as exc:
        _count_client_call(request, exc.status)
        raise
    except Exception:
        _count_client_call(request, 500)
        raise
    _count_client_call(request, response.status)
    return response


def _count_client_call(request, status):
    client, _ = request.get('client_route', ('other', 'other'))
    item = _client_item(request)
    if item is None or _uncounted_path(request.path):
        return
    if client == 'cli':
        stats.count('cli.command', command=item, result=_result_of(status))
    elif client == 'mcp':
        stats.count('mcp.tool', tool=item, result=_result_of(status))


def _result_of(status):
    """ok, refused (the caller wasn't let: 401, 403) or error, from a response's status."""
    return 'refused' if status in (401, 403) else 'error' if status >= 400 else 'ok'

@web.middleware
async def boundary(request, handler):
    # The Unix socket is accessible only to the devbox Unix user. HTTP always
    # requires a token unless explicitly placed behind a trusted auth proxy; the
    # policy comes from the listener the connection arrived on (see _policy).
    policy = _policy(request)
    request['client_route'] = (_client_of(request), _route_class(request))
    misplaced = _token_elsewhere(request)
    if misplaced:
        return web.json_response({'error': misplaced}, status=401)
    if policy != 'unix' and request.path not in _unauthenticated_paths(policy):
        denied = await _denied(request, policy)
        if denied:
            _add_csp(denied, request)
            return denied
        origin = request.headers.get('Origin')
        if origin and urlsplit(origin).netloc != request.host:
            raise web.HTTPForbidden(text='Cross-origin requests are not allowed')
        if (request.method not in ('GET', 'HEAD') and
                (request.method != 'DELETE' or request.can_read_body) and
                request.content_type != 'application/json'):
            raise web.HTTPUnsupportedMediaType(text='Use application/json')
    try:
        response = await handler(request)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers.setdefault('Referrer-Policy', 'same-origin')
        response.headers['X-Frame-Options'] = 'SAMEORIGIN'
        _add_csp(response, request)
        return response
    except store.Conflict as exc:
        return web.json_response({'error': 'notes changed', 'content': exc.content, 'version': exc.version}, status=409)
    except store.AttentionConflict as exc:
        return web.json_response({'error': str(exc), **exc.record}, status=409)
    except widgets.ItemConflict as exc:
        return web.json_response({'error': str(exc), 'widget': exc.widget, 'id': exc.item_id, 'item': exc.item}, status=409)
    except (widgets.AccessDenied, Refused) as exc:
        return web.json_response({'error': str(exc)}, status=403)
    except widgets.RevConflict as exc:
        return web.json_response({'error': str(exc), 'widget': exc.widget, **exc.document}, status=409)
    except providers.Conflict as exc:
        return web.json_response({'error': str(exc), **providers.describe()}, status=409)
    except (ValueError, store.InvalidMeta, KeyError, TypeError) as exc:
        return web.json_response({'error': str(exc)}, status=400)
    except (RuntimeError, OSError, asyncio.TimeoutError) as exc:
        return web.json_response({'error': str(exc) or 'Operation timed out'}, status=503)
    except web.HTTPException:
        raise
    except Exception as exc:  # unhandled: counted by type and place only, then aiohttp answers 500
        stats.count_exception('gateway', exc)
        raise


# Scripts come from this origin only. The few inline ones (the import map, the login form, a
# vendored page's bundle) are allowed by hash, so injected markup cannot run script. WebAssembly
# may compile (the mobile terminal's sixel decoder), JavaScript eval may not. Styles follow
# suit: a page's own <style> blocks are allowed by hash, and a style attribute in markup is not.
CSP_BASE = ("default-src 'none'; font-src 'self' data:; img-src 'self' data: blob:; media-src 'self'; "
            "connect-src 'self'; frame-src 'self'; frame-ancestors 'self'; base-uri 'none'; "
            "form-action 'self'; object-src 'none'; worker-src 'self' blob:; manifest-src 'self'")
_INLINE_SCRIPT = re.compile(r'<script(?P<attrs>[^>]*)>(?P<body>.*?)</script>', re.S | re.I)
_INLINE_STYLE = re.compile(r'<style(?P<attrs>[^>]*)>(?P<body>.*?)</style>', re.S | re.I)


def _inline_hashes(pattern, html):
    """The CSP source for each element of this kind that has its code inline: its sha256 over the exact text.

    The text is read off the finished page, which is safe only while no page embeds request-controlled
    markup: pages come from files, the upstream terminal and gateway strings, and the one user-chosen
    value in a script (a session name) is validated and JSON-encoded. A page that reflects input must
    not be served through this path.
    """
    for match in pattern.finditer(html):
        if 'src=' not in match['attrs'] and 'application/json' not in match['attrs']:
            yield "'sha256-" + base64.b64encode(hashlib.sha256(match['body'].encode()).digest()).decode() + "'"


# The terminal clients (ttyd's xterm.js, driftty and noVNC) are vendored and set inline styles at
# run time, which a hash cannot cover, so their pages keep inline styles; scripts stay strict.
TERMINAL_PREFIXES = ('/s/', '/mobile/', '/browser/', '/static/vendor/driftty/')


def _untagged(path):
    """The path without its release tag: /static/v-<tag>/x serves the same file as /static/x."""
    return re.sub(r'^/static/v-[^/]+/', '/static/', path)


def _csp(html, terminal=False):
    if terminal:
        styles = "'unsafe-inline'"
    else:
        styles = ' '.join(sorted(set(_inline_hashes(_INLINE_STYLE, html))))
    scripts = ' '.join(sorted(set(_inline_hashes(_INLINE_SCRIPT, html))))
    return f"{CSP_BASE}; script-src 'self' 'wasm-unsafe-eval' {scripts}; style-src 'self' {styles}".replace(' ;', ';').rstrip()


_CSP_CACHE_SIZE = 32
_csp_cache = OrderedDict()


def _add_csp(response, request=None):
    """The policy on every HTML page the gateway builds, hashed over that page's own inline scripts."""
    if (type(response) is web.Response and response.content_type == 'text/html' and isinstance(response.body, bytes)
            and 'Content-Security-Policy' not in response.headers):
        terminal = request is not None and _untagged(request.path).startswith(TERMINAL_PREFIXES)
        response.headers['Content-Security-Policy'] = _cached_csp(response, terminal)


def _cached_csp(response, terminal):
    """The policy for this body, computed once per distinct page.

    A terminal page is large and reloaded often, and gunzipping and scanning it costs milliseconds on the
    event loop. The key is a digest of the bytes as sent (still compressed for a proxied page), which is
    far cheaper than the work it saves, and the same bytes always give the same policy.
    """
    key = (terminal, response.headers.get('Content-Encoding') == 'gzip', hashlib.sha256(response.body).digest())
    policy = _csp_cache.get(key)
    if policy is None:
        policy = _csp(_html_text(response), terminal)
        _csp_cache[key] = policy
        while len(_csp_cache) > _CSP_CACHE_SIZE:
            _csp_cache.popitem(last=False)
    else:
        _csp_cache.move_to_end(key)
    return policy


def _html_text(response):
    """The page's markup; a proxied page still gzipped as the upstream sent it is read through its encoding."""
    body = response.body
    if response.headers.get('Content-Encoding') == 'gzip':
        with contextlib.suppress(OSError, zlib.error):
            body = gzip.decompress(body)
    return body.decode('utf-8', 'replace')


def _policy(request):
    """The auth policy for this connection: 'unix', 'token', 'proxy' or 'cloudflare-access'.

    Chosen only by the local socket the connection was accepted on, never by a
    header: DEVBOX_TOKEN_PORT always uses token auth, the main port its mode."""
    sockname = request.transport.get_extra_info('sockname')
    if sockname == request.app['socket']:
        return 'unix'
    if request.app['token_port'] is not None and isinstance(sockname, tuple) and sockname[1] == request.app['token_port']:
        return 'token'
    return request.app['auth']


def _viewer(request):
    """Who the audit names: the Access email, or the auth policy where the connection identifies nobody."""
    return request.get('access_email') or _policy(request)


CLIENTS = ('cli', 'mcp')
UI_MAX_EVENTS = 50
UI_MAX_BYTES = 8 * 1024
LIVE_FLUSH_SECONDS = 300


def _client_of(request):
    """Who called, from the X-Devbox-Client header the CLI and the MCP server send: cli, mcp, or other."""
    sent = request.headers.get('X-Devbox-Client')
    return sent if sent in CLIENTS else 'other'


DESKTOP_CLIENT = re.compile(r'desktop/\d+\.\d+\.\d+([-+][0-9A-Za-z.+-]*)?', re.ASCII)
MAX_CLIENT = 64


def _desktop_client(request):
    """{'client': 'desktop/<version>'} for the audit, or {}. The header is the caller's own word, so only this
    exact shape, capped, is ever written."""
    sent = request.headers.get('X-Devbox-Client', '')
    return {'client': sent} if len(sent) <= MAX_CLIENT and DESKTOP_CLIENT.fullmatch(sent) else {}


def _client_item(request):
    """The command or tool in X-Devbox-Command, as the catalog lists it, or `other` for a name it doesn't.
    None when the header names none. A separate header, so an older CLI that sends only X-Devbox-Client works."""
    item = request.headers.get('X-Devbox-Command', '')
    if not item:
        return None
    listed = telemetry_catalog.CLI_COMMANDS if _client_of(request) == 'cli' else telemetry_catalog.MCP_TOOLS
    return item if item in listed else 'other'


def _uncounted_path(path):
    return path == '/healthz' or path.startswith(('/static/', '/s/', '/browser/'))


def _route_class(request):
    """The API area of the matched route, such as `sessions` for /api/sessions/{name}/open, or `other`. It comes
    from the route's template, never from the path the caller sent."""
    resource = request.match_info.route.resource
    parts = (resource.canonical if resource is not None else '').split('/')
    return parts[2] if len(parts) > 2 and parts[1] == 'api' and parts[2].isalnum() else 'other'


def _push_route(request):
    """The telemetry push: another gateway calling, with a push token that stats_push checks itself."""
    return request.method == 'POST' and request.path == PUSH_PATH


def _export_route(request):
    """The stats export: Grafana calling, with an export token that stats_export_view checks itself."""
    return request.method == 'GET' and request.path == EXPORT_PATH


def _machine_route(request):
    """A route a program calls with its own token. In token mode it skips the access-token check, since its bearer
    is that token. Behind Access it still needs a valid Access JWT, and only these routes accept a service
    token's, which has no email."""
    return _push_route(request) or _export_route(request)


def _token_elsewhere(request):
    """Why a push or export token on any route but its own is refused, or None. So neither can stand in for the
    dashboard's auth or for the other. Behind Access or the auth proxy the bearer is otherwise ignored, so the
    route checks alone wouldn't refuse it there."""
    bearer = _bearer(request)
    if bearer.startswith(stats_collector.TOKEN_PREFIX) and not _push_route(request):
        return 'A push token works only on POST /api/stats/push'
    if bearer.startswith(stats_export.TOKEN_PREFIX) and not _export_route(request):
        return 'An export token works only on GET /api/stats/export'
    return None


def _bearer(request):
    return request.headers.get('Authorization', '').removeprefix('Bearer ').strip()


def _unauthenticated_paths(policy):
    """Access mode has no token form, so `/login` must not be reachable around the JWT check."""
    return ('/healthz',) if policy == 'cloudflare-access' else ('/healthz', '/login')


async def _denied(request, policy):
    """The response that rejects an unauthenticated request, or None if it may proceed."""
    if policy == 'cloudflare-access':
        if await request.app['access'].verify(request, request.app['client'], service_token_ok=_machine_route(request)):
            return None
        return _access_denied(request)
    if _machine_route(request):
        return None  # its bearer is that route's own token, which the route checks
    token = request.app['token'] if policy == 'token' else ''
    cookie = request.cookies.get(COOKIE, '')
    bearer = request.headers.get('Authorization', '').removeprefix('Bearer ')
    if token and not (secrets.compare_digest(cookie, token) or secrets.compare_digest(bearer, token)):
        if request.path.startswith('/api/'):
            return web.json_response({'error': 'Authentication required'}, status=401)
        raise web.HTTPFound('/login')
    return None


def _access_denied(request):
    if request.path.startswith(('/api/', '/s/', '/browser/')):
        return web.json_response({'error': 'Authentication required'}, status=401)
    return web.Response(status=401, content_type='text/html', text=(
        '<!doctype html><meta name="viewport" content="width=device-width"><title>Devbox</title>'
        '<h1>Devbox</h1><p>Sign in through Cloudflare Access.</p>'))


async def login(request):
    # Proxy auth has no token to type, so a tab or form left over from token mode goes to the dashboard.
    if _policy(request) == 'proxy':
        raise web.HTTPSeeOther('/')
    if request.method == 'GET':
        return web.Response(text='''<!doctype html><meta name="viewport" content="width=device-width"><title>Devbox login</title>
<h1>Devbox</h1><form><label>Access token <input type="password" required autocomplete="current-password"></label><button>Sign in</button></form><p role="alert"></p>
<script>document.querySelector('form').onsubmit=async e=>{e.preventDefault();const r=await fetch('/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token:document.querySelector('input').value})});if(r.ok)location.href='/';else document.querySelector('p').textContent='Invalid token';};</script>''', content_type='text/html')
    if request.content_type != 'application/json':
        raise web.HTTPUnsupportedMediaType()
    data = await request.json()
    # The token is checked only where token auth applies; elsewhere it stays '' as before the token port.
    token = request.app['token'] if 'token' in (_policy(request), request.app['auth']) else ''
    if not isinstance(data.get('token'), str) or not secrets.compare_digest(data['token'], token):
        raise web.HTTPUnauthorized()
    return _signed_in(request, token)


def _signed_in(request, token):
    response = web.json_response({'ok': True})
    response.set_cookie(COOKIE, token, httponly=True, samesite='Strict',
                        secure=_cookie_secure(request), max_age=_login_max_age())
    return response


def _login_max_age():
    """The general.login_days setting (DEVBOX_LOGIN_DAYS) in seconds, or None for a cookie the browser drops when it quits.

    The cookie holds the token itself, so a long-lived one stays valid until the token changes.
    """
    days = settings_registry.get('general.login_days')
    return days * 86400 if days > 0 else None


def _cookie_secure(request):
    """Trusting X-Forwarded-Proto is opt-in: any client can send that header."""
    if request.scheme == 'https' or os.environ.get('DEVBOX_SECURE_COOKIE') == '1':
        return True
    if os.environ.get('DEVBOX_TRUST_PROXY') != '1':
        return False
    return request.headers.get('X-Forwarded-Proto', '').split(',')[0].strip().lower() == 'https'


# A page that uses ES modules marks where the import map goes. It is inserted before the
# /static/ rewrite below, so module URLs carry the release tag like every other asset.
IMPORT_MAP_MARKER = '<!--devbox-importmap-->'


def _import_map():
    return '<script type="importmap">' + (WEB / 'ui/importmap.json').read_text().strip() + '</script>'


def _page_config():
    """window.DEVBOX_CONFIG, and the gateway's theme, mode and density defaults for ui/theme/boot.js, which applies them where a browser has no choice of its own.

    The mode is None while it is at its default, so boot.js can tell a theme saved before modes (light,
    dark, system) from one paired with a mode set since.
    """
    config = {'publicHost': store.public_base_url(), 'tailnetHost': '',
              'bao': bool(secrets_config.addr()), 'baoLabel': secrets_config.label()}
    appearance = {key: settings_registry.get('appearance.' + key) for key in ('theme', 'density')}
    mode = settings_registry.resolve('appearance.mode')
    appearance['mode'] = None if mode['source'] == 'default' else mode['value']
    return (f'window.DEVBOX_CONFIG={json.dumps(config)};window.devboxAppearance={json.dumps(appearance)};'
            f'window.devboxThemes={json.dumps(themes.catalog())};')


async def page_config(request):
    return web.Response(text=_page_config(), content_type='application/javascript', headers={'Cache-Control': 'no-store'})


async def themes_css(request):
    """Every theme file in one stylesheet, built-in then custom, so a page paints in its theme with no script."""
    return _css_response(request, *themes.bundle())


def _css_response(request, text, etag):
    """A stylesheet built per request, which the browser revalidates by its ETag."""
    etag = f'"{etag}"'
    headers = {'Cache-Control': 'no-cache', 'ETag': etag}
    if request.headers.get('If-None-Match') == etag:
        return web.Response(status=304, headers=headers)
    return web.Response(text=text, content_type='text/css', headers=headers)


async def user_theme_font(request):
    path = themes.font_file(request.match_info['name'])
    if not path:
        raise web.HTTPNotFound()
    return web.FileResponse(path, headers={'Cache-Control': 'no-cache'})


def page(name):
    text = (WEB / 'pages' / name).read_text()
    text = text.replace(IMPORT_MAP_MARKER, _import_map()).replace('</head>', '<script src="/page-config.js"></script></head>', 1)
    return web.Response(text=text.replace('/static/', f'/static/v-{ASSET_TAG}/'),
                        content_type='text/html', headers={'Cache-Control': 'no-store'})


def _pinned_elsewhere(request, entry):
    """True when the address was made for another session than ENTRY, the one that has the name now."""
    uid = request.query.get('uid')
    return uid is not None and (not entry or entry.get('uid') != uid)


async def view(request):
    rt, name = request.app['runtime'], request.match_info['name']
    mobile = request.path.startswith('/mobile/')
    if mobile and _pinned_elsewhere(request, rt.sessions.get(name)):
        return _session_gone_page()
    if name not in rt.sessions:
        heir = store.successor_of(name, rt.sessions) if store.valid_name(name) else None
        if heir:  # the session handed over (devbox succeed): its page is the successor's now
            raise web.HTTPFound(request.path[:-len(name)] + heir)  # names are [A-Za-z0-9_-]: nothing to quote
        raise web.HTTPNotFound()
    if mobile:
        entry = rt.sessions[name]
        if 'uid' not in request.query:  # so that a reload of this page stays on this session
            raise web.HTTPFound(request.rel_url.update_query(uid=entry['uid']))
        try:
            text = (WEB / 'vendor/driftty/index.html').read_text()
        except FileNotFoundError:
            return web.Response(status=503, text='Mobile client is not installed. Select Desktop in the view toolbar.',
                                headers={'Cache-Control': 'no-store'})
        # Use only the registered backend, never a client-supplied URL.
        return web.Response(text=text.replace('<head>', f'<head><meta name="devbox-terminal-base" content="/s/{entry["uid"]}">', 1),
                            content_type='text/html', headers={'Cache-Control': 'no-store'})
    return page('view.html')


def _session_not_found(rt, name):
    """A 404 for NAME; when NAME handed over to a live successor, the body names it, so an open page can follow."""
    heir = store.successor_of(name, rt.sessions) if store.valid_name(name) else None
    if not heir:
        return web.HTTPNotFound()
    return web.HTTPNotFound(text=json.dumps({'error': '%s handed over to %s' % (name, heir), 'successor': heir}),
                            content_type='application/json')


# Old paths of the files that moved into web/pages/ and the pages/ and ui/ subfolders, and of the classic
# scripts that were in web/legacy/ until they became ui/ modules (from both their flat and legacy/ paths).
# A page opened before a move still loads some of them lazily (PM view: workspace-model, membership,
# home-model, widget-host; view.js: session-actions); static() redirects them to the new path.
# TODO: drop once no page from before the move can still be open.
MOVED_STATIC = {name: 'pages/' + name for name in (
    'index.html', 'home.js', 'view.html', 'widget-host.js',
)} | {old + name.rpartition('/')[2]: 'pages/' + name for old in ('', 'pages/') for name in (
    'settings/settings.html', 'settings/settings.js', 'settings/settings-api.js', 'settings/settings-sections.js',
    'settings/settings-environments.js', 'settings/settings-updates.js',
    'catalog/catalog.html', 'catalog/catalog.js', 'graph/graph.html', 'graph/graph.js',
)} | {old + name.rpartition('/')[2]: 'ui/' + name for old in ('', 'legacy/') for name in (
    'session/workspace-model.js', 'session/home-model.js', 'session/membership.js', 'terminal/typing-lease.js',
    'terminal/client-mode.js', 'terminal/browser-clipboard.js', 'terminal/browser-panel.js',
)} | {old + name: 'ui/' + new for old in ('', 'legacy/') for name, new in (
    ('session-cards.js', 'session/cards-model.js'), ('usage-chip.js', 'session/usage-model.js'),
    ('report-dialog.js', 'app/report-dialog.js'), ('update-banner.js', 'app/update-banner.js'),
)} | {
    'ui/' + name.rpartition('/')[2]: 'ui/' + name for name in (
    'base/html.js', 'base/icons.js', 'base/button.js', 'base/badge.js', 'base/chip.js', 'base/progress.js',
    'base/states.js', 'base/cmd.js', 'base/safe-url.js', 'base/use-poll.js', 'base/markdown.js',
    'base/fields.js', 'base/combobox.js',
    'containers/card.js', 'containers/section.js', 'containers/list.js', 'containers/rail.js',
    'containers/tabbar.js', 'containers/topbar.js', 'containers/splitter.js', 'containers/overlay.js',
    'containers/menu.js', 'containers/thread.js', 'containers/prompt-card.js',
    'theme/tokens.css', 'theme/base.css', 'theme/boot.js', 'theme/theme-model.js', 'theme/terminal-theme.js',
    'widgets/registry.js', 'widgets/legacy-widget.js',
    'widgets/activity/activity.js', 'widgets/activity/activity-model.js',
    'widgets/board/board.js', 'widgets/board/board-model.js', 'widgets/board/board-panel.js',
    'widgets/needs/needs.js', 'widgets/needs/needs-model.js', 'widgets/needs/needs-panel.js',
    'widgets/notes/notes.js', 'widgets/notes/notes-model.js',
    'widgets/todo/todo.js', 'widgets/todo/todo-model.js',
    'session/session-actions.js', 'session/new-session.js', 'session/graph.js', 'session/graph-model.js',
    'session/work-model.js', 'session/layout-model.js', 'session/pane-layout-model.js',
)}


# Kept as parts/ by area; served as one file, so a page makes one request for it.
JOINED_STYLESHEET = 'ui/theme/base.css'


async def static(request):
    name = request.match_info['path']
    tag = ''
    if name.startswith('v-'):
        tag, _, name = name.partition('/')
        tag += '/'
    if name in MOVED_STATIC:
        # Redirect rather than serve: an ES module resolves its relative imports against its own URL.
        raise web.HTTPFound(f'/static/{tag}{MOVED_STATIC[name]}', headers={'Cache-Control': 'no-cache'})
    if name == JOINED_STYLESHEET:
        return _css_response(request, *stylesheet.bundle(WEB / name))
    path = (WEB / name).resolve()
    if not path.is_relative_to(WEB) or not path.is_file():
        raise web.HTTPNotFound()
    # Revalidate every time (a 304 when unchanged), for any URL loaded without the tag.
    if path.suffix == '.html':
        # Read, not streamed, so the policy can hash the page's inline scripts like any other page.
        return web.Response(text=path.read_text(), content_type='text/html', headers={'Cache-Control': 'no-cache'})
    return web.FileResponse(path, headers={'Cache-Control': 'no-cache'})


SESSION_GONE = 'This session has ended or was replaced.'
TTYD_OUTPUT = b'0'  # the first byte of a ttyd message that the terminal prints

# Seconds between pings to the browser. Each terminal websocket is a zellij client, and zellij sizes the
# session to its smallest client: a sleeping phone or a dropped network never sends a close, so without
# a missed pong to end the relay its client would keep the session at its size for every viewer.
TERMINAL_HEARTBEAT = 20
REPORT_WAIT = 5  # seconds a hidden terminal's open waits for its page to say it is shown after all
VIEWER_SWEEP = 5  # seconds between two looks at what only time changes for the viewers


def _env_type(target_type):
    return target_type if target_type in telemetry_catalog.ENV_TYPES else 'other'


async def _relay_websocket(request, client, url, protocols):
    """Relay until either side ends."""
    async with client.ws_connect(url, protocols=protocols, max_msg_size=16*1024*1024) as upstream:
        downstream = web.WebSocketResponse(protocols=protocols, max_msg_size=16*1024*1024, heartbeat=TERMINAL_HEARTBEAT)
        await downstream.prepare(request)
        async def relay(source, dest):
            async for message in source:
                if message.type == aiohttp.WSMsgType.TEXT:
                    await dest.send_str(message.data)
                elif message.type == aiohttp.WSMsgType.BINARY:
                    await dest.send_bytes(message.data)
                elif message.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.ERROR):
                    break
        tasks = [asyncio.create_task(relay(upstream, downstream)), asyncio.create_task(relay(downstream, upstream))]
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await upstream.close()
        await downstream.close()
        return downstream


async def _relay_terminal(request, client, url, protocols, env_type, session, viewer_id):
    """Relay a session's terminal, counted for its viewer while it is connected."""
    registry = request.app['viewers']
    if await _stays_blocked(registry, session, viewer_id):
        return await _refuse_terminal(request, registry, protocols, session, viewer_id)
    terminal = registry.attach(session, viewer_id, can_watch=request.app['runtime'].can_watch(session))
    relay = TerminalRelay(client, url, protocols, registry, terminal)
    try:
        await relay.connect()
        downstream = web.WebSocketResponse(protocols=protocols, max_msg_size=MAX_MESSAGE, heartbeat=TERMINAL_HEARTBEAT)
        await downstream.prepare(request)
        await relay.run(downstream)
        if relay.ended_by_terminal:  # the client may reconnect
            stats.count('perf.ws_reconnect', env_type=_env_type(env_type), side='server')
    finally:
        # The terminal first: a suspended phone answers no close, and waiting for it would hold the size.
        await relay.close()
        registry.detach(terminal)
    await downstream.close(code=relay.close_code)
    return downstream


async def _stays_blocked(registry, session, viewer_id):
    """A page that was just shown opens its terminal and reports on two sockets, so the report may come second."""
    deadline = time.monotonic() + REPORT_WAIT
    while registry.blocked(session, viewer_id):
        if time.monotonic() >= deadline:
            return True
        await asyncio.sleep(0.1)
    return False


async def _refuse_terminal(request, registry, protocols, session, viewer_id):
    """Accept and close normally: the terminal page retries after an HTTP error or any code but 1000."""
    downstream = web.WebSocketResponse(protocols=protocols)
    await downstream.prepare(request)
    registry.refused(session, viewer_id)
    await downstream.close()
    return downstream


def _is_terminal_page(request):
    """True for the terminal's own page opened as a tab (the dashboard's Terminal link), not in a frame.
    Browsers omit Sec-Fetch-Dest over plain HTTP off localhost; the page's own top-window check covers that."""
    return request.method == 'GET' and request.path.endswith('/') and request.headers.get('Sec-Fetch-Dest', 'document') == 'document'


async def _terminal_page(request, entry, port):
    """ttyd's page with the typing lease added: no view page is around it to take the lease."""
    name = next(n for n, v in request.app['runtime'].sessions.items() if v is entry)
    url = f"http://127.0.0.1:{port}{_ttyd_path(request, name)}"
    async with request.app['client'].get(url, headers={'Accept-Encoding': 'identity'}, allow_redirects=False) as upstream:
        _refuse_redirect(upstream)
        text = (await upstream.read()).decode('utf-8', 'replace')
        status, content_type = upstream.status, upstream.headers.get('Content-Type', 'text/html')
    base = f'/static/v-{ASSET_TAG}'
    holder = 'tab-' + secrets.token_hex(8)
    snippet = (f'<link rel="stylesheet" href="{base}/ui/theme/tokens.css">'  # for the view-only label
               f'<script type="module" src="{base}/ui/terminal/view-only.js"></script>'
               f'<script type="module" src="{base}/ui/terminal/terminal-copy.js"></script>'
               f'<script type="module">import {{create}} from "{base}/ui/terminal/typing-lease.js";'
               f'if (window.top === window) create({{holder: {json.dumps(holder)}, via: {json.dumps(name)}}}).watchSelf({json.dumps(name)});</script>')
    body = text.replace('</head>', snippet + '</head>', 1) if '</head>' in text else snippet + text
    response = web.Response(text=body, status=status, headers={'Content-Type': content_type, 'Cache-Control': 'no-store'},
                            zlib_executor_size=16384)  # compressed off the event loop: the page is 734 KB
    response.enable_compression()
    return response


def _ttyd_path(request, name):
    """The path NAME's ttyd knows for this /s/<uid>/ request."""
    return f"{request.app['runtime'].terminal_base(name)}/{request.match_info['path']}"


def _refuse_redirect(upstream):
    """ttyd redirects under its base path, which only the gateway may know."""
    if 300 <= upstream.status < 400:
        raise web.HTTPBadGateway(text='The terminal did not answer')


@contextlib.contextmanager
def _private_upstream_errors():
    """aiohttp's client errors quote the URL, which holds a terminal's private base path: answer and log
    without it."""
    try:
        yield
    except aiohttp.ClientError:
        raise web.HTTPBadGateway(text='The terminal did not answer') from None


def _viewer_id(request):
    """The viewer this terminal belongs to, or None: then it counts as showing while it is connected."""
    viewer_id = request.query.get('viewer')
    return viewer_id if terminal_viewers.valid_id(viewer_id) else None


def _terminal_query(request):
    """The query ttyd gets: without the viewer and the mobile page's `uid`, and without `arg`, which ttyd
    passes to the terminal's command."""
    return request.rel_url.without_query_params('viewer', 'uid', 'arg').query_string


async def proxy(request):
    with _private_upstream_errors():
        return await _proxied(request)


async def _proxied(request):
    rt = request.app['runtime']
    if request.path.startswith('/browser/'):
        if not rt.browser.status()['running']:
            raise web.HTTPServiceUnavailable(text='Start the browser from the Browser panel')
        port, path, query = 6080, '/' + request.match_info['path'], request.query_string
        env_type = session_name = None
    else:
        session_name, entry = rt.session_of_uid(request.match_info.get('uid'))
        if not entry:
            return await _session_gone(request)
        port = entry['port']
        if entry['connection'] != 'connected':
            raise web.HTTPServiceUnavailable(text='Session is disconnected. Reconnect it from its page.')
        path, query = _ttyd_path(request, session_name), _terminal_query(request)
        env_type = (entry.get('target') or {}).get('type', 'unknown')
        if _is_terminal_page(request):
            return await _terminal_page(request, entry, port)
    url = f'http://127.0.0.1:{port}{path}'
    if query:
        url += '?' + query
    client = request.app['client']
    if _is_websocket(request):
        protocols = _websocket_protocols(request)
        if session_name is None:
            return await _relay_websocket(request, client, url, protocols)
        return await _relay_terminal(request, client, url, protocols, env_type, session_name, _viewer_id(request))
    # Pass the body through as sent: ttyd's page is 734 KB plain and 195 KB gzipped, and the
    # workspace loads it once per child terminal it keeps.
    forward = {'Accept-Encoding': request.headers.get('Accept-Encoding', 'identity')}
    async with client.request(request.method, url, data=await request.read(), allow_redirects=False,
                              headers=forward, auto_decompress=False) as upstream:
        _refuse_redirect(upstream)
        headers = {k: v for k, v in upstream.headers.items()
                   if k.lower() in ('content-type', 'cache-control', 'content-encoding', 'vary')}
        return web.Response(body=await upstream.read(), status=upstream.status, headers=headers)


async def _session_gone(request):
    """The answer at a terminal address that names no session, the slot-numbered addresses of older pages among
    them. It never reaches a ttyd, so a page left open can't attach to whoever has the port now."""
    if _is_websocket(request):
        return await _say_session_gone(request)
    return _session_gone_page()


async def _say_session_gone(request):
    """Print it on the open terminal and close normally, after which a terminal page waits for the user
    instead of connecting again by itself."""
    downstream = web.WebSocketResponse(protocols=_websocket_protocols(request))
    await downstream.prepare(request)
    await downstream.send_bytes(TTYD_OUTPUT + SESSION_GONE.encode())
    await downstream.close()
    return downstream


def _session_gone_page():
    return web.Response(status=410, content_type='text/html', headers={'Cache-Control': 'no-store'}, text=(
        '<!doctype html><meta name="viewport" content="width=device-width"><title>Devbox</title>'
        f'<p>{SESSION_GONE}</p><p><a href="/" target="_top">Open the dashboard</a></p>'))


def _is_websocket(request):
    return request.headers.get('Upgrade', '').lower() == 'websocket'


def _websocket_protocols(request):
    return [p.strip() for p in request.headers.get('Sec-WebSocket-Protocol', '').split(',') if p.strip()]


def _preview_slots():
    first, _, last = settings_registry.get('general.preview_ports').partition('-')
    return range(int(first), int(last) + 1) if first else range(0)


def _previews_off(request):
    if _cookie_secure(request):
        return 'Preview ports are plain HTTP, and this dashboard is on HTTPS'
    return request.app['previews'].off_reason()


def _session_port(request):
    name = request.match_info['name']
    if name not in request.app['runtime'].sessions:
        raise _session_not_found(request.app['runtime'], name)
    return name, int(request.match_info['port'])


async def _owned_port(request):
    """(session name, port, the addresses it listens on), or 404 when the session owns no such port."""
    name, port = _session_port(request)
    addresses = await request.app['previews'].owned(name, port)
    if not addresses:
        raise web.HTTPNotFound(text='The session does not listen on this port')
    return name, port, addresses


async def preview(request):
    """A preview's stable link: GET /preview/{name}/{port} redirects to the port that shows it now."""
    name, port, addresses = await _owned_port(request)
    refusal = _previews_off(request) or request.app['previews'].refusal(name, addresses)
    if refusal:
        raise web.HTTPServiceUnavailable(text=refusal)
    try:
        slot = await request.app['previews'].open(name, port)
    except previews.Unavailable as exc:
        raise web.HTTPServiceUnavailable(text=str(exc))
    raise web.HTTPFound(str(URL.build(scheme='http', host=request.url.host, port=slot, path='/')))


async def session_ports(request):
    """GET /api/sessions/{name}/ports: what the session listens on, and how to see each port."""
    rt, name = request.app['runtime'], request.match_info['name']
    if name not in rt.sessions:
        raise _session_not_found(rt, name)
    found = await rt.listening(name)
    off = _previews_off(request)
    return web.json_response({
        'previews': {'enabled': not off, 'reason': off},
        'chrome': rt.browser.status()['available'],
        'ports': None if found is None else [_port_view(request, name, entry, found, off) for entry in found]})


def _port_view(request, name, entry, found, off):
    addresses = [other['address'] for other in found if other['port'] == entry['port']]
    refusal = off or request.app['previews'].refusal(name, addresses)
    link = {'reason': refusal} if refusal else {'path': f"/preview/{name}/{entry['port']}"}
    return {**{k: entry[k] for k in ('port', 'address', 'command')}, 'scope': previews.scope(entry['address']),
            'preview': link}


async def open_port(request):
    """POST /api/sessions/{name}/ports/{port}/open: show an owned port in devbox's own Chrome."""
    name, port, addresses = await _owned_port(request)
    rt = request.app['runtime']
    if not rt.browser.status()['available']:
        raise ValueError("devbox's Chrome is not available on this gateway")
    if rt.sessions[name]['target']['type'] == 'local':
        host = previews.local_host(addresses)
    else:
        host = '127.0.0.1'
    url = URL.build(scheme='http', host=host, port=await rt.loopback_port(name, port), path='/')
    return web.json_response(await rt.browser.open(name, str(url), 'remote'))


async def sessions(request):
    rt = request.app['runtime']
    if request.method == 'POST':
        data = await request.json()
        name = data.get('name', '')
        if not store.valid_new_name(name):
            raise ValueError('Use 1–64 letters, numbers, underscores or hyphens for the name')
        if name in rt.sessions:
            raise ValueError('Session already exists; use Reconnect')
        entry = await rt.ensure(name, data.get('environment') or rt.default_environment, data.get('cwd', ''))
        metadata = {k: data[k] for k in ('title', 'description', 'color') if k in data}
        if metadata:
            store.update_meta(name, metadata)
        return web.json_response(public_entry(rt, name))
    return web.json_response([public_entry(rt, name) for name in rt.sessions])


def public_entry(rt, name):
    entry = rt.sessions[name]
    meta = store.read_meta(name)
    meta['cwd'] = entry['cwd']
    status = rt.status(name)
    if entry['target']['type'] == 'local':
        details = session_details.details(name, meta, status, entry)
    else:
        details = {'started_at': entry['started_at'], 'last_activity_at': max(
            (a.get('updated_at', 0) for a in status['agents']), default=None),
            'agent_names': sorted({a['agent'] for a in status['agents']}),
            'folders': [entry['cwd']], 'repositories': []}
    view_url = store.public_view_url(name)
    links = rt.links(name)
    counters = widgets.counters(name)
    return {**{k: entry[k] for k in ('name', 'port', 'environment', 'connection')}, 'env_type': _env_type(entry['target']['type']),
            **meta, **details, 'parent_gone': bool(meta['parent']) and meta['kind'] != 'shell' and not store.link_valid(meta), **({'restore_status': entry['restore_status']} if entry.get('restore_status') else {}), 'status': status['state'], 'unread': status.get('unread', 0),
            'needs_open': counters['needs_open'], 'todo': counters['todo'], 'blockers': counters['blockers'], 'pr_list': rt.hub.pr_list(name), 'ci_wait': rt.hub.ci_wait(name), 'usage': status_hub.usage_chip(status.get('usage')), 'provider': status.get('provider'), 'model': status.get('model'),
            'attention': rt.hub.attention(name), 'rollup': rt.hub.rollup(name),
            'work_item_shown': work_items.resolve(meta.get('work_item'), (rt.hub.pr_list(name) or [None])[0], rt.hub.branch(name)),
            **({'stuck': status['stuck']} if status.get('stuck') else {}),
            **({'view_url': view_url} if view_url else {}),
            **({'links': links} if links else {}),
            **({'cwd_missing': True} if entry['target']['type'] == 'local' and not os.path.isdir(entry['cwd']) else {}),
            **({'resume': status['resume']} if status.get('resume') else {})}


async def _git_state(rt, name):
    try:
        return web.json_response(await rt.git_status(name))
    except TargetOffline as exc:
        return web.json_response({'error': str(exc)}, status=503)
    except HelperTooOld as exc:
        return web.json_response({'error': str(exc)}, status=501)
    except git_status.GitError as exc:
        return web.json_response({'error': str(exc)}, status=502)


async def session(request):
    rt, name = request.app['runtime'], request.match_info['name']
    if name not in rt.sessions:
        raise _session_not_found(rt, name)
    action = request.match_info.get('action', '')
    data = await request.json() if request.can_read_body else {}
    method = request.method
    if not action:
        if method == 'GET':
            return web.json_response(public_entry(rt, name))
        if method == 'DELETE':
            meta = store.read_meta(name)
            await rt.kill(name, by='user')
            if meta['kind'] == 'shell' and meta['parent'] and _policy(request) != 'unix':
                _audit_user_action(request, [meta['parent']], target=name, action='shell_end', result='delivered')
            return web.Response(status=204)
    if action == 'reconnect' and method == 'POST':
        entry = rt.sessions[name]
        if entry['connection'] == 'connected' and not data.get('force'):  # force: the dashboard's Restart
            raise ValueError('Session is already connected')
        configured = rt.targets.get(entry['environment'])
        if entry['connection'] == 'connected' and (configured is None or not _same_target(entry['target'], configured)):
            raise ValueError('Its environment was retargeted; kill the session and start a new one')  # ensure() would record the new host
        await rt.disconnect(name)
        await rt.ensure(name, entry['environment'], entry['cwd'], expect_target=entry['target'])
        rt.cancel_restore(name)  # a successful manual reconnect replaces any automatic retry
        return web.json_response(public_entry(rt, name))
    if action == 'meta':
        if method == 'GET':
            return web.json_response({**store.read_meta(name), 'cwd': rt.sessions[name]['cwd']})
        if method == 'PATCH':
            if 'kind' in data:
                raise ValueError('kind is set when the session is created')
            if 'merge_policy' in data:
                raise ValueError('merge_policy is set from the PM page')
            if 'cwd' in data:
                cwd = data.pop('cwd')
                if rt.sessions[name]['target']['type'] == 'local':
                    if not isinstance(cwd, str) or not os.path.isabs(cwd) or not os.path.isdir(cwd):
                        raise ValueError('Working directory does not exist')
                else:
                    if name not in rt.remotes:
                        raise ValueError('Reconnect before changing the remote working directory')
                    cwd = (await rt.remotes[name].call({'operation': 'check', 'cwd': cwd}))['cwd']
                rt.sessions[name]['cwd'] = cwd
                rt.save()
            return web.json_response({**store.update_meta(name, data), 'cwd': rt.sessions[name]['cwd']})
    if action == 'work' and method == 'POST':
        return web.json_response(await rt.session_set(name, data))
    if action == 'git' and method == 'GET':
        return await _git_state(rt, name)
    if action == 'notes':
        if method == 'GET':
            content, version = store.read_notes(name)
            return web.json_response({'content': content, 'version': version})
        if method == 'PUT':
            if not isinstance(data.get('content'), str):
                raise ValueError('content must be a string')
            version = store.write_notes(name, data['content'], base_version=data.get('base_version'))
            return web.json_response({'version': version})
    if action in ('adopt', 'detach') and method == 'POST':
        _user_action(request)  # a link gives the parent kill and wait rights: the user decides, never an agent
        parent = data.get('parent') if action == 'adopt' else ''
        if action == 'adopt':
            if not isinstance(parent, str) or not parent:
                raise ValueError('parent is required')
            was = store.parent_session(store.read_meta(name))
            try:
                result = await rt.adopt(name, parent, actor='user', via='dashboard')
            except ValueError as exc:
                _audit_user_action(request, [name], target=name, action='adopt', result='failed:' + str(exc)[:200])
                raise
        else:
            was = store.parent_session(store.read_meta(name))
            result = await rt.detach(name, actor='user', via='dashboard')
        _audit_user_action(request, [name, parent or was], target=name, action=action, choice=parent or was, result='delivered')
        return web.json_response(result)
    if action == 'membership' and method == 'GET':
        _dashboard_only(request)
        return web.json_response({'requests': [r for r in rt.membership_requests.values() if r['parent'] == name]})
    if action in ('membership/accept', 'membership/decline') and method == 'POST':
        _user_action(request)
        request_id = data.get('id')
        pending = rt.membership_requests.get(request_id)
        if not pending or pending['parent'] != name:
            raise ValueError('Unknown or already handled request')
        result = await rt.answer_request(request_id, action.endswith('accept'))
        _audit_user_action(request, [pending['child'], name], target=pending['child'], action=action.partition('/')[2] + '_adoption',
                           choice=name, result='delivered')
        return web.json_response(result)
    if action == 'events' and method == 'GET':
        limit = request.query.get('limit', '')
        return web.json_response({'events': events.read(name, request.query.get('type') or None,
                                                        int(limit) if limit.isdigit() else events.DEFAULT_LIMIT)})
    if action == 'merge-policy' and method == 'POST':
        _user_action(request)  # lets devbox merge PRs as the user: never an agent's choice
        policy = data.get('policy')
        if policy not in store.MERGE_POLICIES:
            raise ValueError('policy must be one of: ' + ', '.join(store.MERGE_POLICIES))
        old = store.read_meta(name)['merge_policy']
        meta = store.update_meta(name, {'merge_policy': policy})
        _audit_user_action(request, [name], target=name, action='merge_policy', choice=policy,
                           text='was ' + old, result='delivered')
        return web.json_response({'merge_policy': meta['merge_policy']})
    if action == 'shell' and method == 'POST':
        _dashboard_only(request)  # a scratch shell is the user's: an agent has devbox spawn
        shell = await rt.open_shell(name)
        _audit_user_action(request, [name, shell['name']], target=shell['name'], action='shell_open', result='delivered')
        return web.json_response(shell)
    if action in ('typing', 'typing/release') and method == 'POST':
        _dashboard_only(request)  # the user typing into a child's terminal; an agent never holds this
        holder = data.get('holder')
        if action == 'typing/release':
            return web.json_response({'released': await asyncio.to_thread(store.release_typing, name, holder)})
        had = await asyncio.to_thread(store.typing_holders, name)  # flock: off the event loop
        try:
            lease = await asyncio.to_thread(store.take_typing, name, holder)  # takes it, or renews this holder's own
        except FileNotFoundError:  # killed since the check above
            raise _session_not_found(rt, name) from None
        via = data.get('via')
        if holder not in had:  # a burst of typing starts, not a renewal
            sessions = [name] + ([via] if isinstance(via, str) and via in rt.sessions and via != name else [])
            await asyncio.to_thread(_audit_user_action, request, sessions, target=name, action='terminal_input', result='delivered',
                                    create=False)  # off the event loop, so a kill may land first
        return web.json_response(lease)
    if action == 'status' and method == 'GET':
        return web.json_response(rt.status(name))
    if action == 'status/ack' and method == 'POST':
        return web.json_response(await rt.ack(name))
    if action == 'links' and method == 'GET':
        return web.json_response(rt.browser.pending(name, request.query.get('viewer'), request.query.get('active') == '1'))
    if action in ('links/claim', 'links/ack') and method == 'POST':
        if action.endswith('claim'):
            result = rt.browser.claim(name, data['id'], data['viewer'])
        else:
            result = rt.browser.ack(name, data['id'], data['viewer'], data['status'])
        return web.json_response(result)
    if action == 'widgets' and method == 'GET':
        return web.json_response(widgets.listing(name))
    if action.startswith('widgets/') and method in ('GET', 'PUT', 'PATCH'):
        return web.json_response(_widget_request(request, name, action.partition('/')[2], data))
    relayed = 'notes' if action == 'notes-command' else action
    if method == 'POST' and action != 'notes' and relayed in rt.OPERATIONS:
        return web.json_response(await rt.operation(name, relayed, data, restricted=_policy(request) == 'unix'))
    raise web.HTTPNotFound()


def _widget_request(request, name, widget, data):
    """GET, PUT or PATCH one widget. The dashboard writes as the user; agents on the Unix
    socket may read here but write only through the `widget` operation."""
    rt = request.app['runtime']
    query = request.query
    if request.method == 'GET':
        return rt.widget_read(name, widget, query.get('scope'), query.get('type') or None, query.get('limit'))
    _refuse_agent_widget_write(request)
    by = widgets.actor(widgets.USER)
    if request.method == 'PATCH':
        result = widgets.patch(name, widget, data.get('ops'), by)
    elif widgets.spec(widget).shape == 'text':
        return widgets.set_text(name, widget, data.get('content'), data.get('base_version'))
    else:
        result = widgets.set_items(name, widget, data.get('items'), by, data.get('base_rev'))
    rt.notify_adders(name, widget, result['changes'], by)
    return result


def _refuse_agent_widget_write(request):
    """The URL names the target, not the caller, so a socket write here could reach any session's
    widgets. The `widget` operation knows the caller and checks it is the target or an ancestor."""
    if _policy(request) == 'unix':
        raise widgets.AccessDenied("agents write widgets with 'devbox widget' (the widget operation), not this route")


FEATURES = ('events-stream', 'answer', 'input', 'messages', 'links', 'ports', 'terminal-viewers', 'view-only-terminals', 'uploads', 'terminal-uid')  # what /api/info lists for every gateway
PING = 25  # seconds between stream heartbeats: under the usual 100 s proxy idle timeout


def _tree_depth(request):
    try:
        depth = int(request.query.get('depth', status_hub.DEPTH))
    except ValueError:
        raise ValueError('depth must be a number') from None
    if not 0 <= depth <= 10:
        raise ValueError('depth must be between 0 and 10')
    return depth


async def tree(request):
    """A snapshot of a PM and its subtree, from the status hub."""
    rt, name = request.app['runtime'], request.match_info['name']
    if name not in rt.sessions:
        raise web.HTTPNotFound()
    return web.json_response(rt.hub.tree(name, _tree_depth(request)), headers={'Cache-Control': 'no-store'})


def _event(kind, data, rev=None):
    ident = '' if rev is None else f'id: {rev}\n'
    return f'event: {kind}\n{ident}data: {json.dumps(data, separators=(",", ":"))}\n\n'.encode()


async def tree_events(request):
    """Server-sent events for a subtree: a snapshot, then patches and actions, and a ping every PING seconds.

    Every connection starts with a fresh snapshot, so a client reconnecting with
    Last-Event-ID needs no replay buffer."""
    rt, name = request.app['runtime'], request.match_info['name']
    if name not in rt.sessions:
        raise web.HTTPNotFound()
    depth = _tree_depth(request)
    if len(rt.hub.subscribers) >= status_hub.MAX_STREAMS:
        return _too_many_streams()
    subscriber, snapshot = rt.hub.subscribe(name, depth)  # right after the cap check: no await between
    return await _stream(request, subscriber, snapshot, lambda changes: name in changes and changes[name] is None)


async def history_view(request):
    """Ended sessions from the history index: ?range=7d|30d|all&q=&epic=, grouped by epic and then PM."""
    rt, query = request.app['runtime'], request.query
    q, epic = query.get('q', ''), query.get('epic', '')
    if len(q) > history.MAX_QUERY or len(epic) > history.MAX_QUERY:
        raise ValueError('q and epic must be at most %d characters' % history.MAX_QUERY)
    found = await asyncio.to_thread(_history, query.get('range', '7d'), q, epic, list(rt.sessions))
    return web.json_response(found, headers={'Cache-Control': 'no-store'})


def _history(range_, q, epic, names):
    """history.query with the uids of the running sessions NAMES, so a group can name a PM that is still live.
    Runs off the event loop: it reads every live meta.json."""
    return history.query(range_, q, epic, {uid: n for n in names for uid in [store.ensure_uid(n)] if uid})


async def stats_view(request):
    """Usage, cost and reliability numbers: ?since=DAYS (default 7), ?install=NAME|all (default this, the local
    rollup; a name reads the rows that install pushed to this collector). Read-only, and open to the control
    socket for `devbox stats`; it reads only counts and enums, never a session's text."""
    try:
        found = await request.app['runtime'].stats_report(request.query.get('install'), request.query.get('since'))
    except stats_collector.UnknownInstall as exc:
        return web.json_response({'error': str(exc)}, status=404)
    return web.json_response(found, headers={'Cache-Control': 'no-store'})


async def stats_export_view(request):
    """GET /api/stats/export?since=DAYS&install=NAME|this|all: the rows as a JSON array of flat records, for
    Grafana. Its guard is the export token, in every auth mode and on the control socket (see _machine_route).
    401 without a live token, 404 unknown install, 400 bad since, 413 too many records."""
    if not await asyncio.to_thread(stats_export.token_ok, _bearer(request)):
        return web.json_response({'error': 'Unknown or revoked export token'}, status=401)
    install = request.query.get('install', stats_collector.ALL)
    since = request.query.get('since', stats_export.DEFAULT_SINCE)
    meter = request.app['runtime'].hub.meter
    try:
        found = await asyncio.to_thread(stats_export.records, install, since, None, meter)
    except stats_collector.UnknownInstall as exc:
        return web.json_response({'error': str(exc)}, status=404)
    except stats_export.TooMany as exc:
        return web.json_response({'error': str(exc)}, status=413)
    return web.json_response(found, headers={'Cache-Control': 'no-store'})


async def telemetry_preview(request):
    """GET /api/telemetry/preview: the next push body plus {consent, dev}. Read-only and open to the control
    socket for `devbox telemetry show`; the body is the one the pusher sends and holds no token."""
    return await _push_view(request, push_body.next_push)


async def telemetry_export(request):
    """GET /api/telemetry/export: every kept rollup row in the push shape, as a download."""
    return await _push_view(request, push_body.export_body, {'Content-Disposition': 'attachment; filename="devbox-telemetry-export.json"'})


async def _push_view(request, build, headers=None):
    meter = request.app['runtime'].hub.meter
    try:
        body = await asyncio.to_thread(_with_state, build, meter)
    except telemetry_catalog.CatalogError as exc:
        return web.json_response({'error': 'The push body failed validation, nothing shown: %s' % exc}, status=422)
    return web.json_response(body, headers={'Cache-Control': 'no-store', **(headers or {})})


def _with_state(build, meter):
    """The push body plus {consent, dev}; reads files, so it runs off the event loop."""
    body = build(meter=meter)
    body.update(consent=stats.telemetry_consent(), dev=bool(os.environ.get('DEVBOX_TELEMETRY_DEV')))
    return body


PUSH_COMPRESSED_MAX = 64 * 1024
PUSH_DECODED_MAX = 512 * 1024


async def stats_push(request):
    """POST /api/stats/push: another gateway's daily rollup rows, for the install its push token names. Not
    dashboard-only: its guard is the push token (see _push_route). 200 {accepted, rejected, min_schema,
    pause_until?}; 400 bad envelope, 413 over a cap, 429 over the rate. 401 means only an unknown or revoked
    token, so the sender stops and asks to be paired again; collecting turned off is 503 with Retry-After, which
    the sender backs off from with its token still valid."""
    token = request.headers.get('Authorization', '').removeprefix('Bearer ').strip()
    name = await asyncio.to_thread(stats_collector.install_for, token)
    if name is None:
        return web.json_response({'error': 'Unknown or revoked push token'}, status=401)
    if not (await asyncio.to_thread(stats_collector.config))['collect']:
        return _push_refused(503, 'This gateway is not collecting', retry_after=3600)
    wait = stats_collector.allow_push(name)
    if wait:
        return _push_refused(429, 'Too many pushes', retry_after=wait)
    try:
        envelope = json.loads(await _push_body(request))
        reply = await asyncio.to_thread(stats_collector.accept_push, token, envelope)
    except stats_collector.TooLarge as exc:
        return _push_refused(413, str(exc))
    except stats_collector.UnknownToken as exc:
        return _push_refused(401, str(exc))
    except (stats_collector.BadEnvelope, ValueError) as exc:  # json.JSONDecodeError and a bad UTF-8 body are ValueErrors
        return _push_refused(400, str(exc))
    print('Stats push from %s: %d accepted, %d rejected' % (name, len(reply['accepted']), len(reply['rejected'])), flush=True)
    return web.json_response(reply)


def _push_refused(status, error, retry_after=None):
    headers = {'Retry-After': str(retry_after)} if retry_after else None
    return web.json_response({'error': error}, status=status, headers=headers)


async def _push_body(request):
    """The push body, decoded. aiohttp undoes Content-Encoding: gzip as it reads, so the compressed cap is checked
    on Content-Length and the decoded cap while reading, which stops a decompression bomb at PUSH_DECODED_MAX."""
    if request.content_length is None or request.content_length > PUSH_COMPRESSED_MAX:
        raise stats_collector.TooLarge('A push needs a Content-Length of at most %d bytes' % PUSH_COMPRESSED_MAX)
    body = bytearray()
    async for chunk in request.content.iter_chunked(64 * 1024):
        body += chunk
        if len(body) > PUSH_DECODED_MAX:
            raise stats_collector.TooLarge('A push decodes to at most %d bytes' % PUSH_DECODED_MAX)
    return body.decode()


async def stats_collector_view(request):
    """GET /api/stats/collector: {collect, pause_until, min_schema, schemas, installs}, for Settings; SCHEMAS are the
    min_schema choices. Dashboard only.
    PATCH {collect?, pause_until?, min_schema?}: the user's collector controls, a user action."""
    _dashboard_only(request)
    if request.method == 'PATCH':
        _user_action(request)
        changes = await request.json()
        await asyncio.to_thread(stats_collector.set_config, changes)
        print('Stats collector changed via %s: %s' % (_policy(request), ', '.join(sorted(changes))), flush=True)
    return web.json_response(await asyncio.to_thread(_collector_state))


def _collector_state():
    return {**stats_collector.config(), 'schemas': list(stats_collector.MIN_SCHEMAS), 'installs': stats_collector.installs(),
            'export': stats_export.view()}


async def stats_create_export_token(request):
    """POST /api/stats/export-token: the export token, shown this once; 400 while one exists. A user action, so
    an agent can't mint one."""
    _user_action(request)
    token = await asyncio.to_thread(stats_export.create)
    print('Stats export token created via %s' % _policy(request), flush=True)
    return web.json_response({'token': token}, status=201)


async def stats_revoke_export_token(request):
    """POST /api/stats/export-token/revoke: the reader's next request gets 401. A user action."""
    _user_action(request)
    try:
        await asyncio.to_thread(stats_export.revoke)
    except stats_export.NoToken as exc:
        return web.json_response({'error': str(exc)}, status=404)
    print('Stats export token revoked via %s' % _policy(request), flush=True)
    return web.json_response(await asyncio.to_thread(_collector_state))


async def stats_add_install(request):
    """POST /api/stats/installs {name}: a new install and its push token, shown this once. A user action, so an
    agent can't pair an install."""
    _user_action(request)
    data = await request.json()
    if not isinstance(data, dict):
        raise ValueError('Body must be {"name": "..."}')
    token = await asyncio.to_thread(stats_collector.add, data.get('name'))
    print('Stats install %s added via %s' % (data['name'], _policy(request)), flush=True)
    return web.json_response({'name': data['name'], 'token': token}, status=201)


async def stats_revoke_install(request):
    """POST /api/stats/installs/{name}/revoke: delete the install's token; its rows stay. A user action."""
    _user_action(request)
    name = request.match_info['name']
    return await _install_change(request, stats_collector.revoke, name, 'revoked')


async def stats_forget_install(request):
    """DELETE /api/stats/installs/{name} {keep_token?}: delete the install's rows and, unless keep_token, its
    token. A user action."""
    _user_action(request)
    data = await request.json() if request.can_read_body else {}
    if not isinstance(data, dict) or not isinstance(data.get('keep_token', False), bool):
        raise ValueError('Body must be {"keep_token": true|false}')
    name = request.match_info['name']
    return await _install_change(request, lambda n: stats_collector.forget(n, data.get('keep_token', False)), name, 'forgotten')


async def _install_change(request, change, name, done):
    try:
        await asyncio.to_thread(change, name)
    except stats_collector.UnknownInstall as exc:
        return web.json_response({'error': str(exc)}, status=404)
    print('Stats install %s %s via %s' % (name, done, _policy(request)), flush=True)
    return web.json_response(await asyncio.to_thread(_collector_state))


async def gateway_events(request):
    """Server-sent events for every session on this gateway, for native clients: a snapshot, then
    patches, actions, links and attention events, and a ping every PING seconds. Last-Event-ID is
    ignored: every connection starts with a fresh snapshot."""
    rt = request.app['runtime']
    if len(rt.hub.subscribers) >= status_hub.MAX_STREAMS:
        return _too_many_streams()
    subscriber, snapshot = rt.hub.subscribe_all()  # right after the cap check: no await between
    return await _stream(request, subscriber, snapshot, lambda changes: False)


async def viewers(request):
    """GET /api/viewers?viewer=ID, a websocket: the client reports which sessions' terminals it has and which it
    is showing, and hears what the other viewers show and which of its terminals were closed."""
    _dashboard_only(request)
    registry, viewer_id = request.app['viewers'], request.query.get('viewer')
    if not terminal_viewers.valid_id(viewer_id):
        raise ValueError('viewer must be 8 to 64 letters, digits, _ or -')
    if request.headers.get('Upgrade', '').lower() != 'websocket':
        raise ValueError('Open this as a websocket')
    if len(registry.links) >= terminal_viewers.MAX_VIEWERS:
        return web.json_response({'error': 'Too many open viewers'}, status=503)
    link = registry.connect(viewer_id)  # right after the cap check: no await between
    socket = web.WebSocketResponse(max_msg_size=64*1024, heartbeat=TERMINAL_HEARTBEAT)
    try:
        await socket.prepare(request)
        tasks = [asyncio.create_task(_read_reports(request.app['runtime'], registry, link, socket)),
                 asyncio.create_task(_write_states(registry, link, socket))]
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        registry.disconnect(link)
    await socket.close()
    return socket


async def _read_reports(rt, registry, link, socket):
    async for message in socket:
        try:
            terminals = terminal_viewers.parse_report(message.json())
        except (ValueError, TypeError) as exc:
            await socket.close(code=aiohttp.WSCloseCode.POLICY_VIOLATION, message=str(exc).encode()[:120])
            return
        registry.report(link, {name: showing for name, showing in terminals.items() if name in rt.sessions})


async def _write_states(registry, link, socket):
    while not link.ended:
        message = registry.take(link)
        if message:
            await socket.send_json(message)
        await link.wake.wait()


async def _sweep_viewers(registry):
    while True:
        await asyncio.sleep(VIEWER_SWEEP)
        registry.sweep()


def _too_many_streams():
    return web.json_response({'error': 'Too many open streams'}, status=503)


async def _stream(request, subscriber, snapshot, ended):
    """Write SNAPSHOT, then the subscriber's events and patches until the client goes away, the
    server stops or ENDED(changes) says the stream is over."""
    rt = request.app['runtime']
    response = web.StreamResponse(headers={
        'Content-Type': 'text/event-stream', 'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no',
        'X-Content-Type-Options': 'nosniff'})
    try:
        await response.prepare(request)
        await response.write(_event('snapshot', snapshot, snapshot['rev']))
        while True:
            try:
                await asyncio.wait_for(subscriber.wake.wait(), PING)
            except asyncio.TimeoutError:
                await response.write(b': ping\n\n')
                continue
            if subscriber.closed:
                break
            rev, changes, pending = subscriber.take()
            for kind, data in pending:
                await response.write(_event(kind, data))
            if changes:
                await response.write(_event('patch', {'rev': rev, 'nodes': changes}, rev))
            if ended(changes):
                break
    except (ConnectionResetError, RuntimeError):
        pass  # the client went away
    finally:
        rt.hub.unsubscribe(subscriber)
    return response


def _relay_page(status, message):
    """Static text only: callback query values are never reflected."""
    return web.Response(status=status, content_type='text/html', headers={
        'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'}, text=(
        '<!doctype html><meta name="viewport" content="width=device-width"><title>Devbox</title>'
        f'<h1>Devbox</h1><p>{message}</p>'))


def _log_callback(state, flow, outcome):
    """One line per callback: a state prefix and the outcome, never the code, token or full state."""
    print(f'oidc-callback state={state[:6] or "-"} flow={flow} outcome={outcome}', flush=True)


async def auth_callback(request):
    """Finish a dashboard OpenBao or Vault login, or replay a relay login to its session's loopback port."""
    state = request.query.get('state', '')
    bao = request.app['bao']
    if bao is not None and bao.owns(state):
        return await _bao_callback(request, bao, state)
    rt = request.app['runtime']
    try:
        name, port = rt.auth_relay.claim(state)
    except auth_relay.Unknown:
        _log_callback(state, 'relay', 'unknown')
        return _relay_page(404, 'No pending login matches this request. Start the login again from the session.')
    except auth_relay.Expired:
        _log_callback(state, 'relay', 'expired')
        return _relay_page(410, 'This login expired. Start it again from the session.')
    if name not in rt.sessions or rt.sessions[name]['connection'] != 'connected':
        _log_callback(state, 'relay', 'disconnected')
        return _relay_page(503, 'The session is not connected. Reconnect it and start the login again.')
    url = f'http://127.0.0.1:{await rt.loopback_port(name, port)}{auth_relay.CALLBACK_PATH}'
    if request.query_string:
        url += '?' + request.query_string
    try:
        async with request.app['client'].get(url, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=10)) as upstream:
            ok = 200 <= upstream.status < 300
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
        ok = False
    _log_callback(state, 'relay', 'replayed' if ok else 'failed')
    if ok:
        return _relay_page(200, 'Signed in. You can close this tab.')
    return _relay_page(502, 'The session did not accept the login. Start it again from the session.')


async def _bao_callback(request, bao, state):
    try:
        nonce = bao.claim(state)
    except auth_relay.Expired:
        _log_callback(state, 'bao', 'expired')
        return _relay_page(410, 'This %s login expired (logins last 5 minutes). Start it again from the dashboard.' % bao.label)
    except auth_relay.Unknown:
        # Raced with another tab using the same link.
        _log_callback(state, 'bao', 'unknown')
        return _relay_page(404, 'This %s login was already used. Start it again from the dashboard.' % bao.label)
    runtime, environment = request.app['runtime'], request.app['runtime'].login_remote()
    store_token = None
    if environment:
        async def store_token(token):
            await runtime.bao_token(environment, {'action': 'write', 'token': token})
    try:
        ttl = await bao.finish(request.app['client'], state, nonce, request.query, store_token)
    except bao_login.BaoError as exc:
        _log_callback(state, 'bao', 'failed')
        return _relay_page(502, '%s login failed: ' % bao.label + html.escape(str(exc)))
    except (HelperTooOld, TargetOffline) as exc:
        _log_callback(state, 'bao', 'write-failed')
        return _relay_page(502, 'Signed in, but the token could not be delivered to %s: ' % html.escape(environment)
                           + html.escape(str(exc)))
    except OSError as exc:
        _log_callback(state, 'bao', 'write-failed')
        return _relay_page(500, 'Signed in, but the token could not be saved: ' + html.escape(exc.strerror or type(exc).__name__))
    _log_callback(state, 'bao', 'claimed')
    expiry = f' It expires in {ttl // 60} min.' if isinstance(ttl, int) and ttl > 0 else ''
    where = 'on ' + html.escape(environment) if environment else 'for every session'
    return _relay_page(200, 'Logged in to %s. The token is in ~/.vault-token %s.' % (bao.label, where)
                       + expiry + ' You can close this tab.')


def _dashboard_only(request):
    """Agents reach the server over the Unix socket; these routes are for a signed-in browser."""
    if _policy(request) == 'unix':
        raise web.HTTPForbidden(text='Only the dashboard can do this')
    if request.method != 'GET' and not request.headers.get('Origin'):
        raise web.HTTPForbidden(text='Origin header required')


USER_ACTION_POLICIES = ('all', 'access-only')


def _user_action(request):
    """A route that acts as the user: dashboard only, and with DEVBOX_USER_ACTIONS=access-only
    only on a listener whose auth an agent can't read (Cloudflare Access or the auth proxy)."""
    _dashboard_only(request)
    if request.app['user_actions'] == 'access-only' and _policy(request) not in ('cloudflare-access', 'proxy'):
        raise web.HTTPForbidden(text='User actions are accepted only through Cloudflare Access or the auth proxy '
                                     '(DEVBOX_USER_ACTIONS=access-only)')


def _capped(value):
    """Answer values for the audit, with every string capped like event text."""
    if isinstance(value, str):
        return events._cap_text(value)
    if isinstance(value, list):
        return [_capped(v) for v in value]
    if isinstance(value, dict):
        return {str(k)[:events.MAX_TEXT]: _capped(v) for k, v in value.items()}
    return value


async def answer_prompt(request):
    """POST /api/sessions/{name}/prompts/{prompt_id}/answer: deliver the user's answer."""
    _user_action(request)
    rt, name, prompt_id = request.app['runtime'], request.match_info['name'], request.match_info['prompt_id']
    if name not in rt.sessions:
        raise web.HTTPNotFound()
    data = await request.json()
    if not isinstance(data, dict):
        raise ValueError('Body must be a JSON object')
    pane = prompt_answer.pane_of(prompt_id)
    given = {k: data[k] for k in ('choice', 'answers', 'text') if k in data}
    return await _run_user_action(request, name, pane, data, 'answer', {'prompt_id': prompt_id, 'answer': given},
                                  {'prompt_id': prompt_id, 'choice': given.get('choice'),
                                   'answers': _capped(given.get('answers')), 'text': given.get('text')})


async def type_input(request):
    """POST /api/sessions/{name}/input: type one line into an idle agent as the user."""
    _user_action(request)
    rt, name = request.app['runtime'], request.match_info['name']
    if name not in rt.sessions:
        raise web.HTTPNotFound()
    data = await request.json()
    if not isinstance(data, dict) or not isinstance(data.get('text'), str) or not data['text'].strip():
        raise ValueError('text is required')
    pane = str(data['pane']) if data.get('pane') not in (None, '') else message_router._primary_pane(rt, name)
    if pane is None:
        raise ValueError('No agent is running in %s' % name)
    return await _run_user_action(request, name, pane, data, 'input', {'pane': pane, 'text': data['text']},
                                  {'prompt_id': None, 'choice': None, 'text': data['text']})


async def _message_targets(rt, name, data):
    """(session, pane) pairs for a user message about NAME: `child` (the thread's other
    session), `pm` (NAME itself) or `children` (all of NAME's children)."""
    to = data.get('to') or 'pm'
    if to == 'children':
        targets = [(c, None) for c in sorted(store.child_links(name)) if c in rt.sessions]
        if not targets:
            raise ValueError('%s has no children' % name)
    else:
        session = name if to == 'pm' else to
        if session not in rt.sessions:
            raise ValueError('Unknown session: %s' % session)
        pane = messages._pane_or_none(data.get('to_pane'))
        targets = [(session, pane)]
    return [(s, p or message_router._primary_pane(rt, s)) for s, p in targets]


async def send_message(request):
    """POST /api/sessions/{name}/messages: send a devbox message as the user (sender `user`)."""
    _user_action(request)
    rt, name = request.app['runtime'], request.match_info['name']
    if name not in rt.sessions:
        raise web.HTTPNotFound()
    data = await request.json()
    if not isinstance(data, dict):
        raise ValueError('Body must be a JSON object')
    targets = await _message_targets(rt, name, data)
    sent = await message_router.send_as_user(rt, targets, data.get('kind'), data.get('body'), data.get('urgency') or None)
    _audit_user_action(request, [name] + [s for s, _ in targets], action='message', kind=data['kind'],
                       to=[a['to'] for a in sent], text=_capped(data['body']))
    return web.json_response({'delivered': sent})


async def upload_chunk(request):
    """POST /api/sessions/{name}/uploads {id, name, size, offset, data}: a chunk of a file the user uploads into
    the session's working directory. {received}, with `path` and `name` once the file is complete."""
    _user_action(request)
    rt, name = request.app['runtime'], _upload_session(request)
    data = await request.json()
    if not isinstance(data, dict):
        raise ValueError('Body must be a JSON object')
    try:
        uploads.check_size(data['size'])
    except uploads.TooLarge as exc:
        return web.json_response({'error': str(exc)}, status=413)
    args = {'upload_id': data['id'], **{key: data[key] for key in ('name', 'size', 'offset', 'data')}}
    return await _upload_response(request, name, rt.upload(name, args), data['size'])


async def cancel_upload(request):
    """DELETE /api/sessions/{name}/uploads/{upload_id}: drop an unfinished upload."""
    _user_action(request)
    name = _upload_session(request)
    return await _upload_response(request, name, request.app['runtime'].cancel_upload(name, request.match_info['upload_id']))


def _upload_session(request):
    name = request.match_info['name']
    if name not in request.app['runtime'].sessions:
        raise web.HTTPNotFound()
    return name


async def _upload_response(request, name, action, size=None):
    """ACTION's answer or what failed, with one audit record for a completed file."""
    try:
        result = await action
    except TargetOffline as exc:
        return web.json_response({'error': str(exc)}, status=503)
    except HelperTooOld as exc:
        return web.json_response({'error': str(exc)}, status=501)
    if 'path' in result:
        _audit_user_action(request, [name], action='upload', target=result['name'],
                           text=_capped(result['path']), size=size, result='delivered')
    return web.json_response(result)


async def message_thread(request):
    """GET /api/sessions/{name}/messages?with=OTHER: the messages between two sessions, both inboxes. With `user`
    it also holds the gateway's own notices (`devbox`, `github`). A OTHER that ended still has its thread while
    NAME's inbox holds its messages. `?threads=1` lists those ended senders instead."""
    _dashboard_only(request)
    rt, name = request.app['runtime'], request.match_info['name']
    if name not in rt.sessions:
        raise web.HTTPNotFound()
    if request.query.get('threads'):
        return web.json_response({'threads': messages.sender_threads(name, rt.sessions)})
    other = request.query.get('with', messages.USER)
    found = messages.thread(name, other)
    if other == messages.USER:
        found += messages.system_thread(name)
    elif other not in rt.sessions and not found:
        raise web.HTTPNotFound()
    if other != messages.USER and other in rt.sessions:  # what the user sent to OTHER belongs to the same conversation
        found += messages.thread(other, messages.USER)
    return web.json_response({'messages': sorted(found, key=lambda m: (m['at'], m['id']))})


async def message_edge_list(request):
    """GET /api/messages/edges: {edges: [{from_uid, to_uid, count, last_at}]}, who messaged whom among the live
    sessions. Counts and times only, never text."""
    _dashboard_only(request)
    names = list(request.app['runtime'].sessions)
    found = await asyncio.to_thread(lambda: message_edges.edges(message_router.live_uids(names)))
    return web.json_response({'edges': found})


async def _run_user_action(request, name, pane, data, action, args, fields):
    """Run ACTION on NAME's PANE, write the audit record, and map the result to a response."""
    rt = request.app['runtime']
    pm = data.get('via_pm')
    pm = pm if isinstance(pm, str) and pm in rt.sessions and pm != name else None
    via = 'pm:' + pm if pm else 'dashboard'
    audit = {'actor': 'user', 'via': via, 'viewer': _viewer(request),
             'policy': request.app['user_actions'], 'target': '%s:%s' % (name, pane), 'action': action,
             'prompt_type': None, **_desktop_client(request), **fields}

    def log(result, prompt_type=None, typed=None):
        record = {**audit, 'prompt_type': prompt_type or ('input' if action == 'input' else None), 'result': result}
        if typed:
            record['typed'] = _capped(typed)
        for session in (name, pm) if pm else (name,):
            events.append(session, 'user_action', **record)

    if store.typing_held(name):
        log('busy')
        return web.json_response({'error': 'busy', 'reason': 'user typing'}, status=423)
    try:
        result = await rt.user_action(name, action, args)
    except TargetOffline:
        log('failed:offline')
        return web.json_response({'error': 'target offline'}, status=503)
    except HelperTooOld as exc:
        log('failed:helper')
        return web.json_response({'error': str(exc)}, status=501)
    except (ValueError, KeyError, TypeError):
        log('failed:invalid')
        raise
    except Exception:
        log('failed:error')
        raise
    outcome, prompt_type = result.get('result'), result.get('prompt_type')
    if outcome == 'delivered':
        log('delivered', prompt_type)
        rt.hub.publish_action({'target': audit['target'], 'prompt_id': fields['prompt_id'],
                               'result': 'delivered', 'via': via})
        return web.json_response({'result': 'delivered'})
    if outcome == 'stale':
        log('stale', prompt_type, result.get('typed'))
        return web.json_response({'error': 'stale', 'prompt': result.get('prompt'), 'reason': result.get('reason'),
                                  **_typed(result)}, status=409)
    if outcome == 'busy':
        log('busy', prompt_type)
        return web.json_response({'error': 'busy', 'reason': result.get('reason')}, status=423)
    reason = str(result.get('reason') or 'failed')
    log('failed:' + reason, prompt_type, result.get('typed'))
    return web.json_response({'error': reason, **_typed(result)}, status=503)


def _typed(result):
    """What an undelivered answer had typed. An older helper doesn't say, and the dashboard must not guess."""
    return {'typed': result['typed']} if isinstance(result.get('typed'), list) else {}


async def bao_status(request):
    _dashboard_only(request)
    bao = request.app['bao']
    if bao is None:
        return web.json_response({'enabled': False})
    runtime = request.app['runtime']
    environment = runtime.login_remote()
    try:
        if environment:
            return web.json_response(await runtime.bao_token(environment, _bao_status_args(bao)))
        return web.json_response(await bao.status(request.app['client']))
    except (HelperTooOld, TargetOffline, ValueError) as exc:
        return web.json_response({'enabled': True, 'error': str(exc)})
    except bao_login.BaoError as exc:
        return web.json_response({'enabled': True, 'error': str(exc)})


def _bao_status_args(bao):
    """The helper's `bao-token` status request; an empty namespace is left out so older helpers still answer."""
    args = {'action': 'status', 'addr': bao.addr, 'label': bao.label}
    return {**args, 'namespace': bao.namespace} if bao.namespace else args


async def bao_start(request):
    _dashboard_only(request)
    bao = request.app['bao']
    if bao is None:
        raise web.HTTPNotFound()
    base = store.public_base_url()
    if not base:
        raise ValueError('DEVBOX_PUBLIC_URL is not set; devbox has no public callback')
    try:
        url = await bao.start(request.app['client'], bao_login.redirect_uri(base))
    except bao_login.BaoError as exc:
        return web.json_response({'error': str(exc)}, status=502)
    return web.json_response({'auth_url': url}, headers={'Cache-Control': 'no-store'})


TARGET_ERRORS = (HelperTooOld, TargetOffline, ValueError)


async def github_status(request):
    _dashboard_only(request)
    gh = request.app['github']
    try:
        status = await gh.status()
    except gh_login.GhError as exc:
        status = {'host': gh_login.HOST, 'error': str(exc), 'env_token': gh_login.env_token(), 'login': gh.progress()}
    # While a login is pending the page polls every few seconds; the target is looked up once it ends.
    pending = status['login']['state'] == 'pending'
    runtime = request.app['runtime']
    watcher = {'watcher': github_health.summary().get('api')}
    target = {} if pending else await _github_target(runtime)
    return web.json_response({**status, **watcher, **target, **_github_remembered(runtime, request.app['github_targets'])})


def _remote_environments(runtime):
    return [name for name, target in runtime.targets.items() if target['type'] != 'local']


def _github_remembered(runtime, targets):
    """What the remembered deliveries add to a status: {'others': the remote environments besides the default one,
    and whether each receives the login, 'stale': the targets that may hold it but no environment names now},
    each left out when empty."""
    current, default = _github_sent(runtime, targets), runtime.login_remote()
    others = [{'environment': name, 'sent': name in current}
              for name in _remote_environments(runtime) if name != default]
    stale = [{'environment': e['name'], 'target': _describe_target(e['target'])}
             for e in targets.entries() if not runtime.names_target(e['name'], e['target'])]
    return {**({'others': others} if others else {}), **({'stale': stale} if stale else {})}


def _github_sent(runtime, targets):
    """The environments that received the login and still name the target it went to."""
    return list(dict.fromkeys(e['name'] for e in targets.entries() if runtime.names_target(e['name'], e['target'])))


def _describe_target(identity):
    """A remembered target in words: `ssh HOST`, or `kubernetes NAMESPACE/SELECTOR`."""
    if identity.get('type') == 'kubernetes':
        context = ' (context %s)' % identity['context'] if identity.get('context') else ''
        return 'kubernetes %s/%s%s' % (identity.get('namespace', '?'), identity.get('selector', '?'), context)
    return '%s %s' % (identity.get('type'), identity.get('host', '?'))


def _github_environments(runtime, targets):
    """The environments that hold the gateway's login or should: the default one, then those it was delivered to."""
    default = runtime.login_remote()
    return list(dict.fromkeys(([default] if default else []) + _github_sent(runtime, targets)))


async def _github_target(runtime):
    """{'target': the gh login on the environment sessions run in}, or {} when they run on the gateway."""
    environment = runtime.login_remote()
    if not environment:
        return {}
    try:
        return {'target': {'environment': environment, **await runtime.gh_token(environment, {'action': 'status'})}}
    except TARGET_ERRORS as exc:
        return {'target': {'environment': environment, 'error': str(exc)}}


def _github_login(runtime, targets):
    """The gateway's GitHub login, which hands each new login on to the environments that receive it."""
    login = gh_login.GhLogin()
    login.on_login = lambda: _after_github_login(runtime, login, targets)
    return login


async def _after_github_login(runtime, login, targets):
    """Forget the watcher's failed reads, so wait-ci takes waits again before its next pass, then deliver the token.
    Returns what the login's progress says about the delivery."""
    github_health.forget('api')
    errors = await _deliver_github_token(runtime, login, targets, _github_environments(runtime, targets))
    default = runtime.login_remote()
    delivered = {'target': default} if default else {}
    if default in errors:
        delivered['target_error'] = errors.pop(default)
    return {**delivered, **({'other_errors': errors} if errors else {})}


async def _deliver_github_token(runtime, login, targets, environments):
    """Store the gateway's gh token on each of ENVIRONMENTS. Returns {environment: error} to show, never raises."""
    if not environments:
        return {}
    async with targets.lock:
        try:
            token = await login.token()
        except gh_login.GhError as exc:
            return dict.fromkeys(environments, str(exc))
        errors = await asyncio.gather(*(_send_github_token(runtime, targets, name, token) for name in environments))
    return {name: error for name, error in zip(environments, errors) if error}


async def _send_github_token(runtime, targets, environment, token):
    """Store TOKEN on ENVIRONMENT. Returns why it failed, or ''. The environment is remembered before the write,
    because a write that fails midway may have left the token there."""
    if environment not in runtime.targets:  # removed while this waited for the lock
        return 'No environment %s' % environment
    identity = runtime.target_identity(environment)
    remembered = {'name': environment, 'target': identity} in targets.entries()
    try:
        targets.add(environment, identity)
        await runtime.gh_token(environment, {'action': 'write', 'token': token})
    except HelperTooOld as exc:  # nothing was written
        if not remembered:
            targets.discard(environment, identity)
        return _delivery_failed(environment, exc)
    except (OSError, *TARGET_ERRORS) as exc:
        return _delivery_failed(environment, exc)
    return ''


def _delivery_failed(environment, exc):
    print('github-login delivery environment=%s outcome=failed' % environment, flush=True)
    return str(exc)


async def github_login(request):
    """Start gh's device login on the gateway; the browser gets the one-time code and the URL to enter it at."""
    _dashboard_only(request)
    try:
        progress = await request.app['github'].start()
    except gh_login.EnvTokenSet as exc:
        return web.json_response({'error': str(exc)}, status=409)
    except gh_login.GhError as exc:
        return web.json_response({'error': str(exc)}, status=502)
    return web.json_response(progress, headers={'Cache-Control': 'no-store'})


async def github_push(request):
    """Copy the gateway's gh login to one environment: the default one, or the one named in the body."""
    _dashboard_only(request)
    runtime, targets = request.app['runtime'], request.app['github_targets']
    body = await request.json() if request.can_read_body else {}
    environment = body.get('environment') or runtime.login_remote()
    if environment not in _remote_environments(runtime):
        raise web.HTTPNotFound()
    errors = await _deliver_github_token(runtime, request.app['github'], targets, [environment])
    if errors:
        return web.json_response({'error': 'Not delivered to %s: %s' % (environment, errors[environment])}, status=502)
    target = await _github_target(runtime) if environment == runtime.login_remote() else {}
    return web.json_response({**target, **_github_remembered(runtime, targets)})


async def github_logout(request):
    """Log the gateway's gh out, then, best effort, every environment that received the login."""
    _dashboard_only(request)
    runtime = request.app['runtime']
    try:
        status = await request.app['github'].logout()
    except gh_login.EnvTokenSet as exc:
        return web.json_response({'error': str(exc)}, status=409)
    except gh_login.GhError as exc:
        return web.json_response({'error': str(exc)}, status=502)
    return web.json_response({**status, **await _github_targets_logout(runtime, request.app['github_targets'])})


async def _github_targets_logout(runtime, targets):
    """Log the environments' gh out after the gateway's. A failure is reported on its environment, which stays
    remembered, and never undoes the gateway's logout."""
    async with targets.lock:
        environments_ = _github_environments(runtime, targets)
        results = await asyncio.gather(*(_github_target_logout(runtime, targets, name) for name in environments_))
    errors = {name: error for name, error in zip(environments_, results) if error}
    default = runtime.login_remote()
    out = {}
    if default in errors:
        out['target'] = {'environment': default, 'error': errors.pop(default)}
    elif default:
        out = await _github_target(runtime)
    if errors:
        out['other_errors'] = errors
    return {**out, **_github_remembered(runtime, targets)}


async def _github_target_logout(runtime, targets, environment):
    """Log ENVIRONMENT's gh out and forget that target. Returns why it is still logged in, or ''."""
    if environment not in runtime.targets:  # removed while this waited for the lock; its entry is now stale
        return ''
    identity = runtime.target_identity(environment)
    try:
        await runtime.gh_token(environment, {'action': 'logout'})
        targets.discard(environment, identity)
    except (OSError, *TARGET_ERRORS) as exc:
        return 'Still logged in on %s: %s' % (environment, exc)
    return ''


async def github_forget(request):
    """Stop warning about an old target, once the user has logged gh out there."""
    _dashboard_only(request)
    runtime, targets = request.app['runtime'], request.app['github_targets']
    body = await request.json()
    async with targets.lock:
        for entry in targets.entries():
            if (entry['name'] == body.get('environment') and _describe_target(entry['target']) == body.get('target')
                    and not runtime.names_target(entry['name'], entry['target'])):
                targets.discard(entry['name'], entry['target'])
    return web.json_response(_github_remembered(runtime, targets))


def _audit_user_action(request, sessions, **fields):
    """A user_action event in each of SESSIONS' logs: who, what, and the result."""
    for name in dict.fromkeys(sessions):
        try:
            events.append(name, 'user_action', actor='user', via='dashboard', viewer=_viewer(request),
                          **_desktop_client(request), **fields)
        except (OSError, ValueError) as exc:
            print('Could not audit %s on %s: %s' % (fields.get('action'), name, exc), flush=True)


async def spawn_top_level(request):
    rt, data = request.app['runtime'], await request.json()
    parent = data.pop('parent', None)
    if parent is None:
        return web.json_response(await rt.spawn(None, data))
    # A user adding a child to a PM from its page; an agent spawns with `devbox spawn` instead.
    _dashboard_only(request)
    if parent not in rt.sessions:
        raise ValueError('Unknown parent session')
    data.pop('pane', None)  # the link names the session; a pane is an agent's detail
    try:
        result = await rt.spawn(parent, data)
    except Exception as exc:
        _audit_user_action(request, [parent], target=data.get('name') or '', action='spawn', text=data.get('prompt') or '',
                           result='failed:' + str(exc)[:200])
        raise
    _audit_user_action(request, [parent, result['name']], target=result['name'], action='spawn',
                       choice=data.get('agent') or 'claude', text=data.get('prompt') or '', result='delivered')
    return web.json_response(result)


async def browser(request):
    browser = request.app['runtime'].browser
    if request.method == 'POST':
        await browser.start()
    elif request.method == 'DELETE':
        await browser.stop()
    return web.json_response(browser.status())


async def targets(request):
    """GET /api/environments: every environment with its configuration and source file.
    POST /api/environments/{name}/bootstrap: install or update the helper on the target."""
    rt = request.app['runtime']
    if request.method == 'GET':
        return web.json_response(environments.describe(rt.targets, rt.default_environment))
    name = request.match_info['name']
    config = await environments.resolve(_target(rt, name))
    if config['type'] == 'local':
        raise ValueError('Local environment is installed with the image')
    return web.json_response({'message': await bootstrap.bootstrap(config)})


def _target(rt, name):
    if name not in rt.targets:
        raise ValueError('Unknown environment %s' % name)
    return rt.targets[name]


async def edit_target(request):
    """PUT /api/environments/{name}: add or replace an ssh or kubernetes environment in the
    dashboard's environments file. DELETE removes one the dashboard added. Dashboard only."""
    _user_action(request)
    rt, name = request.app['runtime'], request.match_info['name']
    if request.method == 'PUT':
        if request.query.get('create') and name in rt.targets:  # Add never replaces, even after another tab added the name
            return web.json_response({'error': '%s already exists; edit it instead' % name}, status=409)
        config = await request.json()
        async with rt.lock:  # removing a provider checks the environments that name it under the same lock
            _check_default_provider(config)
            await asyncio.to_thread(environments.save, name, config)
            rt.reload_targets()
    else:
        async with rt.lock:  # ensure() checks its environment under the same lock, so none is mid-connect to this one
            _check_removable(rt, name)
            await asyncio.to_thread(environments.remove, name)
            rt.reload_targets()
    print('Environment %s %s via %s' % (name, 'saved' if request.method == 'PUT' else 'removed', _policy(request)), flush=True)
    return web.json_response(environments.describe(rt.targets, rt.default_environment))


def _check_default_provider(config):
    provider = config.get('default_provider') if isinstance(config, dict) else None
    if provider and provider not in providers.load():
        raise ValueError('Unknown provider %s; add it under Providers first' % provider)


def _check_removable(rt, name):
    """Refuse to remove an environment that sessions or the default need, unless the environments
    file has one of the same name to take its place."""
    if name in environments.load(environments.path()):
        return
    if name in (rt.default_environment, settings_registry.get('general.default_environment')):
        raise ValueError('%s is the default environment; choose another default first' % name)
    if rt.sessions_in(name):
        raise ValueError('Sessions run in %s: %s' % (name, ', '.join(rt.sessions_in(name))))


async def providers_view(request):
    """GET /api/providers: the model providers, the presets Add offers, and whether each key
    reference resolves. Never a key. Dashboard only: the checks use the user's OpenBao login.
    With keys=0 the key checks are skipped (key_state is None), for a form that only needs the list."""
    _dashboard_only(request)
    return web.json_response(await _providers_listing(request.app['runtime'], request.query.get('keys') != '0'))


def _harness_entries(target, environment, sessions, remotes):
    """Each harness description with whether ENVIRONMENT can start it and why not. TARGET, SESSIONS and
    REMOTES are the snapshot taken on the event loop for the worker thread."""
    if target and target.get('type') != 'local':
        remote = _harness_remote(environment, target, sessions, remotes)
        problem = ('Connect to %s to start Pi there' % environment if remote is None
                   else pi_helper_problem(remote, environment, 'start Pi'))
        available = not problem
    else:
        checked = pi_install.check()
        available, problem = checked['supported'], checked['problem']
    items = []
    for item in harnesses.public():
        entry = dict(item)
        if entry['id'] == 'pi':
            entry['available'], entry['problem'] = available, problem
        items.append(entry)
    return items


def _harness_remote(environment, target, sessions, remotes):
    """A connected helper bound to ENVIRONMENT's current TARGET, for its Pi capabilities."""
    for name, session_environment, session_target in sessions:
        remote = remotes.get(name)
        if remote is not None and session_environment == environment:
            if _same_target(session_target, target):
                return remote
    return None


def _harness_snapshot(runtime, environment):
    """What the harness worker may read: the target, session bindings and connected helpers as of now."""
    target = runtime.targets.get(environment)
    sessions = [(name, entry.get('environment'), entry.get('target') or {})
                for name, entry in list(runtime.sessions.items())]
    return target, sessions, dict(runtime.remotes.items())


async def harnesses_view(request):
    """GET /api/harnesses?environment=NAME: agent choices and controls for the New session forms."""
    _dashboard_only(request)
    runtime = request.app['runtime']
    environment = request.query.get('environment') or runtime.default_environment
    if environment not in runtime.targets:
        raise web.HTTPNotFound(text='Unknown environment %s' % environment)
    target, sessions, remotes = _harness_snapshot(runtime, environment)
    items = await asyncio.to_thread(_harness_entries, target, environment, sessions, remotes)
    return web.json_response({'environment': environment, 'harnesses': items})


async def provider_models_view(request):
    """GET /api/providers/{id}/models?agent=claude|codex|pi&environment=NAME: the provider's tool-capable models
    that AGENT can run, cached for ten minutes. For Pi (`id=pi`, `agent=pi`) it is Pi's own configured model
    list, never a devbox provider; another provider named pi still works for Claude and Codex. A list that
    can't be read is an answer with `error` and `free_text`, so the form keeps a free-text Model field and
    offers Retry. A provider on a loopback URL is read by the helper of a remote ENVIRONMENT: its sessions
    don't share the gateway's localhost. For Claude Code on a provider devbox can pick a model on, `auto` is
    what `--model auto` picks now (Runtime.model_choice)."""
    _dashboard_only(request)
    rt, ident = request.app['runtime'], request.match_info['id']
    agent = request.query.get('agent') or 'claude'
    if ident == 'pi' and agent == 'pi':
        try:
            answer = await rt.list_pi_models(request.query.get('environment'))
        except (HelperTooOld, TargetOffline, RuntimeError, ValueError) as exc:
            answer = {'models': [], 'billing': 'per_token', 'source': 'pi', 'free_text': True, 'error': str(exc)}
        return web.json_response(answer)
    config = providers.load().get(ident)
    if config is None:
        raise web.HTTPNotFound(text='Unknown provider %s' % ident)
    target = rt.model_target(config, request.query.get('environment'))
    listing = provider_models.list_models(ident, login_remote=rt.login_remote(), target=target)
    if agent != 'claude' or not providers.can_choose(config):
        return web.json_response(provider_models.for_agent(await listing, agent))
    result, auto = await asyncio.gather(listing, rt.model_choice(ident, config, request.query.get('environment')))
    return web.json_response({**provider_models.for_agent(result, agent), 'auto': auto})


async def provider_spend_view(request):
    """GET /api/providers/{id}/spend?environment=NAME: what the provider's key has spent of the limit set in
    Settings, with the `message` a spawn there would give; {limit: null} without a limit. Spend that can't be read
    is an answer with `error`. Dashboard only: the key may be read with the user's OpenBao login."""
    _dashboard_only(request)
    ident = request.match_info['id']
    config = providers.load().get(ident)
    if config is None:
        raise web.HTTPNotFound(text='Unknown provider %s' % ident)
    spend = await request.app['runtime'].provider_spend(ident, config, request.query.get('environment'))
    if spend is None:
        return web.json_response({'limit': None})
    return web.json_response({**spend, 'message': provider_spend.message(ident, config, spend)})


async def edit_provider(request):
    """PUT /api/providers/{id}: add or replace a provider in local.toml. A pasted `api_key` is saved
    to devbox's or the user's own OpenBao or Vault path first, or with `api_key_store: keychain` to the Mac's Keychain,
    and only its reference is kept. DELETE removes
    one the dashboard added. Both take `base_version`. The body is never logged."""
    _user_action(request)
    rt, ident = request.app['runtime'], request.match_info['id']
    if request.method == 'PUT':
        body = await request.json()
        if request.query.get('create') and any(row['id'] == ident for row in providers.describe()['providers']):
            return web.json_response({'error': '%s already exists; edit it instead' % ident}, status=409)
        config = await _save_provider(rt, ident, body)
        print('Provider %s saved via %s, key %s' % (ident, _policy(request), config.get('key') or 'not set'), flush=True)
    else:
        async with rt.lock:  # saving an environment checks its default_provider under the same lock
            _check_provider_removable(rt, ident)
            await asyncio.to_thread(providers.remove, ident, request.query.get('base_version'))
        print('Provider %s removed via %s' % (ident, _policy(request)), flush=True)
    return web.json_response(await _providers_listing(rt))


async def _save_provider(rt, ident, body):
    """Validate, save a pasted key, then write local.toml; a failure after the key is stored says so."""
    if not isinstance(body, dict):
        raise ValueError('Body must be a JSON object')
    body = dict(body)
    pasted, base_version = body.pop('api_key', None), body.pop('base_version', None)
    store = _key_store(body.pop('api_key_store', None))
    config = providers.validate(ident, body)
    providers.check_version(base_version)  # before the key goes anywhere
    if pasted:
        config['key'] = await _save_key(rt, store, ident, pasted)
    try:
        await asyncio.to_thread(providers.save, ident, config, base_version)
    except (providers.Conflict, ValueError, OSError) as exc:
        if not pasted:
            raise
        raise RuntimeError('The key was saved to %s, but the provider was not: %s' % (_store_name(store), exc)) from None
    return config


async def move_provider_key(request):
    """POST /api/providers/{id}/move-key: copy the provider's key from the user's OpenBao or Vault path to devbox's
    own and use it from there. `remove_old` also deletes the user's copy; `base_version` as for edit_provider. The
    answer is the listing with `moved`: {ref, old_copy: removed or kept, detail}."""
    _user_action(request)
    rt, ident, body = request.app['runtime'], request.match_info['id'], await request.json()
    if not isinstance(body, dict):
        raise ValueError('Body must be a JSON object')
    ref = await _move_key(rt, ident, body.get('base_version'))
    print('Provider %s key moved via %s to %s' % (ident, _policy(request), ref), flush=True)
    moved = {'ref': ref, **(await _old_copy(rt, ident, body.get('remove_old') is True))}
    return web.json_response({**await _providers_listing(rt), 'moved': moved})


async def _move_key(rt, ident, base_version):
    """Copy the key, then point the provider at the copy. The old copy stays until the provider uses the new one."""
    listing = await asyncio.to_thread(providers.describe)
    row = next((row for row in listing['providers'] if row['id'] == ident), None)
    if row is None or not _movable(row):
        raise ValueError("%s has no key to move: only a provider added in the dashboard, with its key at your personal "
                         "path, can move to devbox's own path (secrets.provider_path)" % ident)
    version = base_version or listing['version']
    providers.check_version(version)  # before the key goes anywhere
    ref = (await _provider_keys(rt, {'action': 'move', 'provider': ident}))['ref']
    try:
        await asyncio.to_thread(providers.save, ident, {**row['config'], 'key': ref}, version)
    except (providers.Conflict, ValueError, OSError) as exc:
        raise RuntimeError('The key was copied to %s, but the provider still uses your copy: %s' % (ref, exc)) from None
    return ref


def _movable(row):
    return ('error' not in row and row['source'] == 'dashboard' and bool(providers.own_path())
            and row['config'].get('key') == providers.personal_ref(row['id']))


async def _old_copy(rt, ident, remove):
    """What became of the user's copy after a move. A failed delete is reported, not raised: the move is done."""
    old = providers.personal_ref(ident)
    if not remove:
        return {'old_copy': 'kept', 'detail': ''}
    users = sorted(name for name, config in providers.load().items() if config.get('key') == old)
    if users:
        return {'old_copy': 'kept', 'detail': '%s still uses it' % ', '.join(users)}
    try:
        await _provider_keys(rt, {'action': 'remove-personal', 'provider': ident})
    except (HelperTooOld, TargetOffline, ValueError, RuntimeError, OSError, asyncio.TimeoutError) as exc:
        return {'old_copy': 'kept', 'detail': str(exc) or 'timed out'}
    return {'old_copy': 'removed', 'detail': ''}


def _key_store(store):
    """Where a pasted key goes: None for the OpenBao or Vault path, 'keychain' on a native Mac."""
    if store not in (None, 'keychain'):
        raise ValueError('api_key_store is keychain or left out')
    if store == 'keychain' and not keychain.available():
        raise ValueError('The Keychain is only available on a native macOS install')
    return store


def _store_name(store):
    if store == 'keychain':
        return 'the Keychain'
    return "devbox's own %s path" % secrets_config.label() if providers.own_path() else 'your %s path' % secrets_config.label()


async def _save_key(rt, store, ident, pasted):
    """The reference PASTED is now stored under. The Keychain is this machine's, wherever the OpenBao login lives."""
    if store == 'keychain':
        return await asyncio.to_thread(key_ref.write_keychain, ident, pasted)
    return (await _provider_keys(rt, {'action': 'write', 'provider': ident, 'key': pasted}))['ref']


def _check_provider_removable(rt, ident):
    users = sorted(name for name, config in rt.targets.items() if config.get('default_provider') == ident)
    if users:
        raise ValueError('%s is the default provider of %s; choose another there first' % (ident, ', '.join(users)))


# A key check runs once per listing; an unreachable OpenBao shows as an error badge, not a hung page.
KEY_CHECK_TIMEOUT = 15


async def _providers_listing(rt, keys=True):
    listing = await asyncio.to_thread(providers.describe)
    refs = [row['config'].get('key') or '' for row in listing['providers'] if 'error' not in row]
    states = await _key_states(rt, refs) if keys else {}
    for row in listing['providers']:
        row['key_state'] = states.get(row['config'].get('key') or '') if 'error' not in row else None
        row['movable'] = _movable(row)
    return {**listing, 'presets': providers.PRESETS,
            'secrets': {'available': bool(secrets_config.addr()), 'label': secrets_config.label(),
                        'keychain': keychain.available(), 'provider_path': providers.own_path()}}


async def _key_states(rt, refs):
    """key_ref.check's answer for REFS: bao references where the OpenBao login lives, the rest here."""
    stored = [ref for ref in refs if ref.startswith('bao:')]
    states = await _local_key_states([ref for ref in refs if ref not in stored])
    return {**states, **(await _stored_key_states(rt, stored))}


async def _stored_key_states(rt, refs):
    if not refs:
        return {}
    try:
        return (await asyncio.wait_for(_provider_keys(rt, {'action': 'check', 'refs': refs}), KEY_CHECK_TIMEOUT))['keys']
    except HelperTooOld as exc:
        return await _states_on_an_old_helper(rt, refs, exc)
    except (TargetOffline, ValueError, RuntimeError, OSError, asyncio.TimeoutError) as exc:
        return _all_failed(refs, exc)


async def _states_on_an_old_helper(rt, refs, exc):
    """A helper that can't read devbox's own path can still check the other references."""
    others = [ref for ref in refs if not providers.is_own(ref)]
    if len(others) == len(refs):
        return _all_failed(refs, exc)
    return {**_all_failed([ref for ref in refs if ref not in others], exc), **(await _stored_key_states(rt, others))}


def _all_failed(refs, exc):
    return {ref: {'state': 'error', 'detail': str(exc) or 'timed out'} for ref in refs}


async def _local_key_states(refs):
    """Off the event loop: a keychain: reference runs `security`, which can wait on a locked Keychain."""
    try:
        return await asyncio.wait_for(asyncio.to_thread(key_ref.check, refs), KEY_CHECK_TIMEOUT)
    except asyncio.TimeoutError:
        return {ref: {'state': 'error', 'detail': 'timed out'} for ref in refs}


async def _provider_keys(rt, args):
    """Run a key_ref operation where the OpenBao logins live: on the remote environment, or here."""
    args = {**args, **secrets_config.for_helper()}
    environment = rt.login_remote()
    if environment:
        return await rt.provider_key(environment, args)
    return await asyncio.to_thread(key_ref.operation, args)


async def test_target(request):
    """POST /api/environments/{name}/test: reach the target and check its helper."""
    _dashboard_only(request)
    rt = request.app['runtime']
    _target(rt, request.match_info['name'])
    return web.json_response(await rt.test_environment(request.match_info['name']))


async def target_doctor(request):
    """GET /api/environments/{name}/doctor: devbox doctor as the target's helper sees it."""
    rt = request.app['runtime']
    _target(rt, request.match_info['name'])
    try:
        return web.json_response(await rt.target_doctor(request.match_info['name']))
    except (HelperTooOld, TargetOffline) as exc:
        return web.json_response({'error': str(exc)}, status=502)


async def _doctor_data(app):
    rt = app['runtime']
    data = await asyncio.to_thread(diagnostics.report)
    return {**data, 'environments': list(rt.targets), 'sessions': [
        {'name': n, 'connection': rt.status(n)['connection'], 'agents': [
            {k: a.get(k) for k in ('agent', 'pane', 'state', 'source', 'updated_at', 'pid', 'pid_start')}
            for a in rt.status(n)['agents']]} for n in rt.sessions],
        'hooks': {agent: path.exists() for agent, path in diagnostics.MANAGED_SETTINGS.items()},
        'update': updates.doctor(rt), 'github': github_health.summary(), 'ci_push': rt.pr_events.stats(),
        'autocompact': {role: child_session.autocompact_for(role) for role in ('worker', 'pm')},
        'telemetry': await asyncio.to_thread(_telemetry_doctor, app)}


def _telemetry_doctor(app):
    """Consent, pairing and collector warnings for `devbox doctor`: the collector's host and whether a token is
    set, never the token."""
    state, paired = stats.telemetry_consent(), stats_pairing.view()
    return {'enabled': state['enabled'], 'source': state['source'], 'paired': paired['paired'],
            'collector_host': paired['collector_host'], 'token_set': paired['token_set'],
            'unpaired_by_collector': paired['unpaired_by_collector'], 'last_push': paired['last_push'],
            'paused': paired['paused_until'], 'outdated': paired['outdated'], 'dev': paired['dev'],
            'warnings': _access_scope_warnings(app)}


def _access_scope_warnings(app):
    """A warning when Access can't be scoping service tokens to the stats routes in use. The gateway refuses a JWT
    whose audience isn't listed, so with one audience those routes share the dashboard's application, or their
    callers can't get in. Several audiences don't prove the scoping is right, so they give no warning."""
    routes = _machine_routes_in_use()
    if app['auth'] != 'cloudflare-access' or len(set(app['access'].config.audiences)) > 1 or not routes:
        return []
    return ['DEVBOX_ACCESS_AUD lists one Access application, so %s has none of its own: a service token let in '
            'there can reach the dashboard\'s paths too, or can\'t get in at all. See '
            'docs/install/cloudflare-access.md' % ' and '.join(routes)]


def _machine_routes_in_use():
    """The routes that programs call with a service token: the push while collecting, the export once it has a token."""
    push = ['POST ' + PUSH_PATH] if stats_collector.config()['collect'] else []
    return push + (['GET ' + EXPORT_PATH] if stats_export.view() else [])


async def telemetry_consent_get(request):
    """GET /api/telemetry/consent: {enabled, source, locked}. Dashboard only."""
    _dashboard_only(request)
    return web.json_response(await asyncio.to_thread(stats.telemetry_consent))


async def telemetry_consent_set(request):
    """POST /api/telemetry/consent {enabled}: the user's Send choice. A user action, so an agent can't opt them in.
    400 when DO_NOT_TRACK, DEVBOX_TELEMETRY or a config lock decides."""
    _user_action(request)
    body = await request.json() if request.can_read_body else {}
    if not isinstance(body, dict) or not isinstance(body.get('enabled'), bool):
        raise ValueError('Body must be {"enabled": true|false}')
    return web.json_response(await asyncio.to_thread(stats.set_consent, body['enabled']))


async def telemetry_pairing(request):
    """GET /api/telemetry/pairing: the pairing card's state and what a push sends, from the catalog. Dashboard only."""
    _dashboard_only(request)
    return web.json_response(await asyncio.to_thread(_pairing_view))


def _pairing_view():
    sent = [{'name': name, 'purpose': event.purpose} for name, event in sorted(telemetry_catalog.EVENTS.items())]
    return {**stats_pairing.view(), 'consent': stats.telemetry_consent(), 'sent': sent}


async def telemetry_pair(request):
    """POST /api/telemetry/pair {url, token, access_id?, access_secret?}: pair with a collector and start sending.
    A user action, so an agent can't pair the install with a collector it controls. The tokens are never logged."""
    _user_action(request)
    body = await request.json() if request.can_read_body else {}
    if not isinstance(body, dict) or not all(isinstance(body.get(k) or '', str) for k in _PAIR_KEYS):
        raise ValueError('Body must be {"url", "token", "access_id"?, "access_secret"?} strings')
    async with request.app['runtime'].lock:  # the consent check and the pairing write, with no other pair between
        found = await asyncio.to_thread(stats_pairing.pair, *(body.get(k) for k in _PAIR_KEYS))
    print('Telemetry paired with %s via %s' % (found['collector_host'], _policy(request)), flush=True)
    request.app['pusher'].wake()
    return web.json_response(await asyncio.to_thread(_pairing_view))


_PAIR_KEYS = ('url', 'token', 'access_id', 'access_secret')


async def telemetry_unpair(request):
    """POST /api/telemetry/unpair: forget the collector and its tokens; the pusher stops at once. A user action."""
    _user_action(request)
    async with request.app['runtime'].lock:
        was = (await asyncio.to_thread(stats_pairing.view))['collector_host']
        await asyncio.to_thread(stats_pairing.unpair)
    print('Telemetry unpaired from %s via %s' % (was, _policy(request)), flush=True)
    return web.json_response(await asyncio.to_thread(_pairing_view))


async def telemetry_ui(request):
    """POST /api/telemetry/ui {events: [{name, fields}]}: the dashboard's feature counts. Dashboard only, at
    most 50 events and 8 KiB. Each counts once, and only a name in stats.UI_EVENTS: the catalog decides the
    rest, so a free string or a made-up value is counted as dropped, never stored."""
    _dashboard_only(request)
    if (request.content_length or 0) > UI_MAX_BYTES:
        raise web.HTTPRequestEntityTooLarge(max_size=UI_MAX_BYTES, actual_size=request.content_length)
    body = await request.json()
    events = body.get('events') if isinstance(body, dict) else None
    if not isinstance(events, list):
        raise ValueError('Body must be {"events": [{"name", "fields"}]}')
    for event in events[:UI_MAX_EVENTS]:
        _count_ui_event(event)
    if len(events) > UI_MAX_EVENTS:
        stats.count('telemetry.dropped', reason='cap')
    return web.json_response({'accepted': min(len(events), UI_MAX_EVENTS)})


def _count_ui_event(event):
    if isinstance(event, dict) and event.get('name') == 'error.exception':
        fields = event.get('fields')
        return stats.count_exception_fields({**fields, 'source': 'web'} if isinstance(fields, dict) else {})
    named = isinstance(event, dict) and event.get('name') in stats.UI_EVENTS and isinstance(event.get('fields', {}), dict)
    declared = telemetry_catalog.EVENTS.get(event['name']) if named else None
    if named and event['name'] == 'perf.ws_reconnect' and event.get('fields', {}).get('side') != 'tree_stream':
        stats.count('telemetry.dropped', reason='bad_field')  # side=server is the gateway's own count
    elif declared and declared.kind == 'histogram':
        stats.observe_value(event['name'], event.get('value'), **{str(k): v for k, v in event.get('fields', {}).items()})
    elif named:
        stats.count_fields(event['name'], event.get('fields', {}))
    else:
        stats.count('telemetry.dropped', reason='bad_request')


async def doctor(request):
    return web.json_response(await _doctor_data(request.app))


REPORT_DEFAULT_SECTIONS = ('version', 'doctor', 'environment')


async def report_preview(request):
    """POST /api/report: the redacted report for the chosen sections and the prefilled issue link.

    The dashboard shows `body` exactly as the browser will send it; `full` is set when the link
    carries a summary and the full text belongs on the clipboard.
    """
    _dashboard_only(request)
    try:
        data = await request.json()
    except ValueError:
        raise ValueError('Invalid JSON') from None
    session = data.get('session')
    if session is not None and session not in request.app['runtime'].sessions:
        raise ValueError('Unknown session')
    selected = [i for i in data.get('sections', REPORT_DEFAULT_SECTIONS) if i in report.SECTIONS]
    doctor_info = {'reachable': True, 'data': await _doctor_data(request.app)}
    sections = await asyncio.to_thread(report.build, doctor_info, None, bool(data.get('names')), session)
    url, body, full = report.issue(sections, str(data.get('title') or 'devbox report')[:200], selected)
    return web.json_response({'sections': [{'id': s['id'], 'title': s['title'], 'lines': len(s['lines'])} for s in sections],
                              'selected': selected, 'body': body, 'url': url, 'full': full},
                             headers={'Cache-Control': 'no-store'})


async def updates_status(request):
    """GET /api/updates: this release, the newest one offered and how to install it.
    ?refresh=1 asks GitHub now (at most once a minute) instead of waiting for the next check."""
    if request.query.get('refresh') == '1':
        await updates.refresh(force=True)
    return web.json_response(updates.summary(request.app['runtime']))


async def update_apply(request):
    """POST /api/updates/apply: Update now. Dashboard only. It waits for a safe moment like auto mode
    (409 busy with the reason) unless {"force": true}, and installs a release without signed
    checksums only with {"unverified": true} (409 unverified otherwise)."""
    _user_action(request)
    body = await request.json() if request.can_read_body else {}
    if not isinstance(body, dict):
        raise ValueError('Body must be a JSON object')
    rt = request.app['runtime']
    offer = updates.available(updates.load_state(), settings_registry.get('updates.channel'))
    if not offer:
        raise ValueError('No update is available')
    if not offer.get('verified') and body.get('unverified') is not True:
        return web.json_response({'error': 'unverified', 'version': offer['version']}, status=409)
    safe, reason = updates.safe_moment(rt)
    if not safe and body.get('force') is not True:
        return web.json_response({'error': 'busy', 'reason': reason}, status=409)
    await asyncio.to_thread(updates.apply, offer['version'], offer.get('verified'))
    print('Update to v%s started via %s' % (offer['version'], _policy(request)), flush=True)
    return web.json_response({'started': offer['version']}, status=202)


async def dotfiles_status(request):
    """GET /api/dotfiles: whether the dotfiles checkout is up to date and how the last sync went.
    ?refresh=1 fetches first, which changes none of the user's files."""
    return web.json_response(await request.app['runtime'].dotfiles_summary(request.query.get('refresh') == '1'))


async def dotfiles_start(request):
    """POST /api/dotfiles/sync and /install: start one and return at once; GET /api/dotfiles follows it.
    Both run code from the user's repository, so an agent may never ask. The body's `path` is the checkout
    the user saw: 409 when the setting has changed since, or when one is running."""
    _user_action(request)
    body = await request.json()
    if not isinstance(body, dict) or not isinstance(body.get('path'), str):
        raise ValueError('Body must be a JSON object with the checkout path')
    jobs, kind = request.app['runtime'].dotfiles, request.path.rpartition('/')[2]
    try:
        jobs.start(kind, body['path'])
    except dotfiles.Refused as exc:
        return web.json_response({'error': str(exc)}, status=409)
    print('Dotfiles %s started via %s' % (kind, _policy(request)), flush=True)
    return web.json_response(await jobs.summary(), status=202)


async def settings(request):
    """GET /api/settings: every gateway-wide setting with its value and source.
    PATCH: set or reset (null) settings in local.toml; dashboard only, never an agent."""
    if request.method == 'GET':
        return web.json_response({'sections': settings_registry.describe(), 'hidden': settings_registry.hidden_values()})
    _user_action(request)
    changes = await request.json()
    if not isinstance(changes, dict) or not changes:
        raise ValueError('Body must be a JSON object of settings')
    restart = await asyncio.to_thread(settings_registry.update, changes)
    print('Settings changed via %s: %s' % (_policy(request), ', '.join(sorted(changes))), flush=True)
    return web.json_response({'sections': settings_registry.describe(), 'hidden': settings_registry.hidden_values(), 'restart_required': restart})


def _gateway_info(app):
    """What both /api/info and /api/settings/about say about this gateway."""
    return {'version': release.version(), 'auth_mode': app['auth'], 'user_actions': app['user_actions'],
            'token_port': app['token_port'] is not None}


async def info(request):
    """GET /api/info: what a native client needs before it shows anything an older gateway would lack."""
    rt = request.app['runtime']
    return web.json_response({**_gateway_info(request.app), 'features': _features(rt),
                              'public_url': store.public_base_url(), 'server_time': time.time()})


def _features(rt):
    """What this gateway has, whoever asks: whether the caller may act is `user_actions`."""
    return [*FEATURES, *(['browser'] if rt.browser.status()['available'] else [])]


async def settings_about(request):
    """GET /api/settings/about: what the Security, About and Agents sections show, none of it secret."""
    return web.json_response({**_gateway_info(request.app), 'install': _install_type(),
                              'logs': _log_hint(), 'token_login': bool(request.app['token']),
                              'environments_file': str(environments.path()), 'environments_local_file': str(environments.local_path()),
                              'agents': _agent_clis()})


def _agent_clis():
    """{agent: {installed}} for the agent CLIs on the gateway's PATH; a PATH lookup only, so the page stays fast."""
    return {agent: {'installed': bool(shutil.which(agent))} for agent in child_session.AGENTS}


def _install_type():
    if os.environ.get('DEVBOX_NATIVE'):
        return 'native'
    return 'kubernetes' if os.environ.get('KUBERNETES_SERVICE_HOST') else 'container'


def _log_hint():
    """Where this install's gateway log is, as a path or the command that shows it."""
    if os.environ.get('DEVBOX_NATIVE'):
        return str(Path.home() / 'Library/Logs/devbox/gateway.log')
    return 'kubectl logs deploy/devbox' if os.environ.get('KUBERNETES_SERVICE_HOST') else 'docker compose logs devbox'


async def restart_gateway(request):
    """POST /api/settings/restart: end the process cleanly. launchd (KeepAlive) and the container
    restart policy start it again; running sessions live in Zellij and are reattached."""
    _user_action(request)
    print('Gateway restart requested via %s' % _policy(request), flush=True)
    asyncio.get_running_loop().call_later(1, os.kill, os.getpid(), signal.SIGTERM)
    return web.json_response({'restarting': True})


async def rotate_token(request):
    """POST /api/settings/rotate-token: a new access token. Every other signed-in browser must sign in again;
    this one gets the new cookie. The token itself is never returned: it is in the token file."""
    _user_action(request)
    if not request.app['token']:
        raise ValueError('This gateway does not use an access token')
    token = secrets.token_urlsafe(32)
    await asyncio.to_thread(_write_token, request.app['token_file'], token)
    request.app['token'] = token
    print('Access token rotated via %s' % _policy(request), flush=True)
    return _signed_in(request, token)


def _write_token(file, token):
    fd, temp = tempfile.mkstemp(dir=file.parent, prefix='.access-token.')
    try:
        with os.fdopen(fd, 'w') as out:
            out.write(token)
        os.replace(temp, file)
    except BaseException:
        os.unlink(temp)
        raise


async def lifecycle(app):
    app['client'] = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, sock_connect=10))
    task = asyncio.create_task(app['runtime'].poll())
    restore = asyncio.create_task(app['runtime'].restore())
    prune = asyncio.create_task(_prune_collector())
    live = asyncio.create_task(_flush_live_counters())
    push = asyncio.create_task(app['pusher'].run())
    sweep = asyncio.create_task(_sweep_viewers(app['viewers']))
    yield
    for pending in (sweep, push, live, prune, restore, task):
        pending.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await pending
    await app['github'].close()
    await app['runtime'].close()
    await app['client'].close()


async def _flush_live_counters():
    """Read the live counters at start, write them every 5 minutes and when the gateway stops."""
    try:
        await asyncio.to_thread(stats.load_live)
        while True:
            await asyncio.sleep(LIVE_FLUSH_SECONDS)
            await _flush_live()
    finally:
        await _flush_live()


async def _flush_live():
    try:
        await asyncio.to_thread(stats.flush_live)
    except OSError as exc:
        print('Live counters not saved: %s' % exc, flush=True)


async def _prune_collector():
    """Once a day, drop the collector's rows older than its retention; a push prunes its own install too."""
    while True:
        try:
            await asyncio.to_thread(stats_collector.prune_all)
        except OSError as exc:
            print('Stats collector prune failed: %s' % exc, flush=True)
        await asyncio.sleep(86400)


async def _close_streams(app):
    app['runtime'].hub.close()
    app['viewers'].close()


def create_app(runtime=None):
    app = web.Application(middlewares=[client_counts, boundary], client_max_size=2*1024*1024)
    app['runtime'] = runtime or Runtime()
    app['viewers'] = terminal_viewers.TerminalViewers()
    app['socket'] = os.environ.get('DEVBOX_SOCKET', '/tmp/devbox-control.sock')
    token_file = Path(os.environ.get('DEVBOX_TOKEN_FILE', str(Path(store.state_dir()) / 'access-token')))
    auth = os.environ.get('DEVBOX_AUTH_MODE', 'token')
    if auth not in ('token', 'proxy', 'cloudflare-access'):
        raise ValueError('DEVBOX_AUTH_MODE must be token, proxy or cloudflare-access')
    app['auth'] = auth
    app['user_actions'] = os.environ.get('DEVBOX_USER_ACTIONS', 'all')
    if app['user_actions'] not in USER_ACTION_POLICIES:
        raise ValueError('DEVBOX_USER_ACTIONS must be all or access-only')
    app['token_port'] = _token_port()
    app['token_file'] = token_file
    app['bao'] = bao_login.from_env()
    app['github_targets'] = gh_targets.GhTargets()
    app['github'] = _github_login(app['runtime'], app['github_targets'])
    app['pusher'] = pusher.Pusher(app['runtime'].hub.meter)
    if auth == 'cloudflare-access':
        app['access'] = access_auth.CloudflareAccess.from_env()
    if auth == 'token' or app['token_port'] is not None:
        if not token_file.exists():
            token_file.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(token_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'w') as f:
                f.write(secrets.token_urlsafe(32))
        app['token'] = token_file.read_text().strip()
        if len(app['token']) < 24:
            raise ValueError('Access token must have at least 24 characters')
    else:
        app['token'] = ''
    app['previews'] = previews.Previews(app['runtime'], lambda: app['token'], COOKIE, _preview_slots(), bind_host(), auth)
    app.on_cleanup.append(lambda app: app['previews'].close())
    app.cleanup_ctx.append(lifecycle)
    app.on_shutdown.append(lambda app: _close_streams(app))
    app.router.add_get('/healthz', lambda _: web.json_response({'ok': True}))
    app.router.add_route('*', '/login', login)
    app.router.add_get('/', lambda _: page('index.html'))
    app.router.add_get('/view/{name}', view)
    app.router.add_get('/mobile/{name}', view)
    app.router.add_get('/page-config.js', page_config)
    app.router.add_get('/themes.css', themes_css)
    app.router.add_get('/static/user-themes/fonts/{name}', user_theme_font)
    app.router.add_get('/static/{path:.*}', static)
    app.router.add_get(auth_relay.CALLBACK_PATH, auth_callback)
    app.router.add_route('*', '/s/{uid:[0-9a-f]{32}}/{path:.*}', proxy)
    app.router.add_route('*', '/s/{slot:\\d{1,3}}/{path:.*}', proxy)  # pages from before uid addresses
    app.router.add_route('*', '/browser/{path:.*}', proxy)
    app.router.add_get('/api/info', info)
    app.router.add_get('/api/widgets', lambda _: web.json_response(sorted(p.name for p in (WEB / 'widgets').glob('*.js'))))
    app.router.add_post('/api/spawn', spawn_top_level)
    app.router.add_route('*', '/api/sessions', sessions)
    app.router.add_route('*', '/api/sessions/{name}', session)
    app.router.add_get('/preview/{name}/{port:\\d+}', preview)
    app.router.add_get('/api/sessions/{name}/ports', session_ports)
    app.router.add_post('/api/sessions/{name}/ports/{port:\\d+}/open', open_port)
    app.router.add_get('/api/sessions/{name}/tree', tree)
    app.router.add_get('/api/sessions/{name}/tree/events', tree_events)
    app.router.add_get('/api/events', gateway_events)
    app.router.add_get('/api/viewers', viewers)
    app.router.add_get('/api/history', history_view)
    app.router.add_get('/api/stats', stats_view)
    app.router.add_get('/api/telemetry/preview', telemetry_preview)
    app.router.add_get('/api/telemetry/export', telemetry_export)
    app.router.add_get('/api/telemetry/consent', telemetry_consent_get)
    app.router.add_post('/api/telemetry/consent', telemetry_consent_set)
    app.router.add_post('/api/telemetry/ui', telemetry_ui)
    app.router.add_get('/api/telemetry/pairing', telemetry_pairing)
    app.router.add_post('/api/telemetry/pair', telemetry_pair)
    app.router.add_post('/api/telemetry/unpair', telemetry_unpair)
    app.router.add_post(PUSH_PATH, stats_push)
    app.router.add_get(EXPORT_PATH, stats_export_view, allow_head=False)
    app.router.add_post('/api/stats/export-token', stats_create_export_token)
    app.router.add_post('/api/stats/export-token/revoke', stats_revoke_export_token)
    app.router.add_route('GET', '/api/stats/collector', stats_collector_view)
    app.router.add_route('PATCH', '/api/stats/collector', stats_collector_view)
    app.router.add_post('/api/stats/installs', stats_add_install)
    app.router.add_post('/api/stats/installs/{name}/revoke', stats_revoke_install)
    app.router.add_delete('/api/stats/installs/{name}', stats_forget_install)
    app.router.add_post('/api/sessions/{name}/prompts/{prompt_id}/answer', answer_prompt)
    app.router.add_post('/api/sessions/{name}/input', type_input)
    app.router.add_post('/api/sessions/{name}/messages', send_message)
    app.router.add_post('/api/sessions/{name}/uploads', upload_chunk)
    app.router.add_delete('/api/sessions/{name}/uploads/{upload_id}', cancel_upload)
    app.router.add_get('/api/sessions/{name}/messages', message_thread)
    app.router.add_get('/api/messages/edges', message_edge_list)
    app.router.add_route('*', '/api/sessions/{name}/{action:.*}', session)
    app.router.add_route('*', '/api/browser', browser)
    app.router.add_get('/api/environments', targets)
    app.router.add_post('/api/environments/{name}/bootstrap', targets)
    app.router.add_post('/api/environments/{name}/test', test_target)
    app.router.add_get('/api/environments/{name}/doctor', target_doctor)
    app.router.add_route('PUT', '/api/environments/{name}', edit_target)
    app.router.add_route('DELETE', '/api/environments/{name}', edit_target)
    app.router.add_get('/api/harnesses', harnesses_view)
    app.router.add_get('/api/providers', providers_view)
    app.router.add_get('/api/providers/{id}/models', provider_models_view)
    app.router.add_get('/api/providers/{id}/spend', provider_spend_view)
    app.router.add_post('/api/providers/{id}/move-key', move_provider_key)
    app.router.add_route('PUT', '/api/providers/{id}', edit_provider)
    app.router.add_route('DELETE', '/api/providers/{id}', edit_provider)
    app.router.add_get('/api/doctor', doctor)
    app.router.add_get('/settings', lambda _: page('settings/settings.html'))
    app.router.add_get('/graph', lambda _: page('graph/graph.html'))
    app.router.add_get('/history', lambda _: page('history/history.html'))
    app.router.add_get('/stats', lambda _: page('stats/stats.html'))
    app.router.add_get('/dev/components', lambda _: page('catalog/catalog.html'))
    app.router.add_route('*', '/api/settings', settings)
    app.router.add_get('/api/updates', updates_status)
    app.router.add_post('/api/updates/apply', update_apply)
    app.router.add_get('/api/dotfiles', dotfiles_status)
    app.router.add_post('/api/dotfiles/sync', dotfiles_start)
    app.router.add_post('/api/dotfiles/install', dotfiles_start)
    app.router.add_post('/api/report', report_preview)
    app.router.add_get('/api/settings/about', settings_about)
    app.router.add_post('/api/settings/restart', restart_gateway)
    app.router.add_post('/api/settings/rotate-token', rotate_token)
    app.router.add_get('/api/bao', bao_status)
    app.router.add_post('/api/bao/login', bao_start)
    app.router.add_get('/api/github', github_status)
    app.router.add_post('/api/github/login', github_login)
    app.router.add_post('/api/github/logout', github_logout)
    app.router.add_post('/api/github/push', github_push)
    app.router.add_post('/api/github/forget', github_forget)
    return app


def _token_port():
    """DEVBOX_TOKEN_PORT as an int, or None when unset or empty."""
    value = os.environ.get('DEVBOX_TOKEN_PORT', '')
    if not value:
        return None
    if not value.isdigit() or not 0 < int(value) < 65536:
        raise ValueError('DEVBOX_TOKEN_PORT must be a TCP port number')
    if int(value) == int(os.environ.get('DEVBOX_PORT', '7680')):
        raise ValueError('DEVBOX_TOKEN_PORT must differ from DEVBOX_PORT')
    return int(value)


def bind_host():
    """TCP listen address. A container publishes its port, so all interfaces; a native
    install sets 127.0.0.1 so the gateway is never reachable from the laptop's network."""
    return os.environ.get('DEVBOX_BIND_HOST', '').strip() or '0.0.0.0'


async def main():
    stats.count_previous_crash()
    app = create_app()
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    socket_path = Path(app['socket'])
    socket_path.unlink(missing_ok=True)
    unix = web.UnixSite(runner, str(socket_path))
    await unix.start()
    socket_path.chmod(0o600)
    host = bind_host()
    await web.TCPSite(runner, host, int(os.environ.get('DEVBOX_PORT', '7680'))).start()
    if app['token_port'] is not None:
        await web.TCPSite(runner, host, app['token_port']).start()
    print('Devbox ready. Access token file: ' + os.environ.get('DEVBOX_TOKEN_FILE', str(Path(store.state_dir()) / 'access-token')), flush=True)
    if app['token_port'] is not None:
        print(f"Token-auth listener on port {app['token_port']}; keep it off public ingress.", flush=True)
    import signal
    stop = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    try:
        await stop.wait()
    finally:
        await runner.cleanup()
        socket_path.unlink(missing_ok=True)


def run():
    """Run the gateway. A non-zero exit leaves the crash marker that the next start counts."""
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except BaseException as exc:
        if not (isinstance(exc, SystemExit) and not exc.code):
            stats.count_exception('gateway', exc)
            stats.flush_live()  # main()'s flush already ran, so this count would die with the process
            stats.mark_crash()
        raise


if __name__ == '__main__':
    run()
