#!/usr/bin/env python3
"""Render /dev/components to PNGs with headless Chromium (no devbox server, no login).

Usage: scripts/render_catalog.py [OUT_DIR]   (default: catalog-screenshots)

One full-page shot per built-in theme and mode (themes/themes.json: light, dark, grove, grove dark, high contrast) and screen (desktop 1280x800,
phone 390x844). Exits 1 if the page logs a console error or a fixture fails to render, but
the CI job that runs it is not a merge gate. Needs `pip install playwright`.
"""
import http.server
import json
import mimetypes
import os
import sys
import threading
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / 'app/web'
IMPORT_MAP_MARKER = '<!--devbox-importmap-->'
THEME_DIR = WEB / 'ui/theme/themes'
MANIFEST = json.loads((THEME_DIR / 'themes.json').read_text())['themes']


def shots(manifest):
    """shot name -> the theme and mode boot.js stores: the default theme's are light and dark, a two-mode
    theme's are its id and id-dark, a one-mode theme's is its id."""
    out = {}
    for theme in manifest:
        for mode in theme['modes']:
            name = mode if theme['id'] == 'graphite' else theme['id'] + ('-dark' if len(theme['modes']) == 2 and mode == 'dark' else '')
            out[name] = (theme['id'], mode)
    return out


THEMES = shots(MANIFEST)
# name -> (viewport, density, the fixture frame width)
SCREENS = {
    'desktop': ({'width': 1280, 'height': 800}, 'compact', '1040px'),
    'phone': ({'width': 390, 'height': 844}, 'comfortable', '380px'),
}


def catalog_html():
    """catalog.html with the import map in place, as server.page() serves it."""
    importmap = '<script type="importmap">' + (WEB / 'ui/importmap.json').read_text().strip() + '</script>'
    themes = f'<script>window.devboxThemes={json.dumps(MANIFEST)};</script>'
    return (WEB / 'pages/catalog/catalog.html').read_text().replace(IMPORT_MAP_MARKER, importmap).replace('</head>', themes + '</head>', 1)


def themes_css():
    """The theme files in manifest order, as the gateway's /themes.css serves them."""
    return '\n'.join((THEME_DIR / t['file']).read_text() for t in MANIFEST if t.get('file'))


def shot_name(theme, screen):
    return f'catalog-{theme}-{screen}.png'


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split('?')[0]
        if path == '/dev/components':
            return self._send(catalog_html().encode(), 'text/html; charset=utf-8')
        if path == '/themes.css':
            return self._send(themes_css().encode(), 'text/css')
        if path == '/favicon.ico':  # the browser asks for it unprompted; not a problem
            self.send_response(204)
            return self.end_headers()
        target = (WEB / path[len('/static/'):]).resolve() if path.startswith('/static/') else None
        if target and WEB in target.parents and target.is_file():
            return self._send(target.read_bytes(), mimetypes.guess_type(target.name)[0] or 'application/octet-stream')
        self.send_error(404)

    def _send(self, body, content_type):
        self.send_response(200)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def serve():
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def render(browser, url, out, theme, screen):
    """One screenshot; returns the problems the page showed."""
    viewport, density, width = SCREENS[screen]
    context = browser.new_context(viewport=viewport)
    context.add_init_script(
        f"localStorage.setItem('devbox.theme', '{THEMES[theme][0]}'); localStorage.setItem('devbox.mode', '{THEMES[theme][1]}');"
        f" localStorage.setItem('devbox.density', '{density}')")
    page = context.new_page()
    problems = []
    page.on('console', lambda m: m.type == 'error' and problems.append(f'console: {m.text}'))
    page.on('pageerror', lambda e: problems.append(f'page error: {e}'))
    page.on('requestfailed', lambda r: problems.append(f'request failed: {r.url}'))
    page.on('response', lambda r: r.status >= 400 and problems.append(f'{r.status}: {r.url}'))
    page.goto(url)
    try:
        page.wait_for_selector('.cat-group', timeout=15000)
        # Set the width directly: clicking the catalog's Width control would close the open-menu fixture.
        page.evaluate("w => document.querySelector('.cat-main').style.setProperty('--cat-w', w)", width)
        page.evaluate('document.fonts.ready')
        problems += [f'fixture: {e}' for e in page.locator('.cat-err').all_inner_texts()]
    except Exception as e:
        problems.append(f'did not render: {str(e).splitlines()[0]}')
    page.screenshot(path=str(out / shot_name(theme, screen)), full_page=True)
    context.close()
    return [f'{shot_name(theme, screen)}: {p}' for p in problems]


def summary(out, problems):
    lines = ['### /dev/components screenshots', '', '| Theme | Desktop 1280x800 | Phone 390x844 |', '|---|---|---|']
    lines += [f'| {t} | `{shot_name(t, "desktop")}` | `{shot_name(t, "phone")}` |' for t in THEMES]
    lines += ['', 'Download the `ui-catalog-screenshots` artifact below.']
    if problems:
        lines += ['', '**Problems**', ''] + [f'- {p}' for p in problems]
    return '\n'.join(lines) + '\n'


def main(argv):
    from playwright.sync_api import sync_playwright
    out = Path(argv[1] if len(argv) > 1 else 'catalog-screenshots')
    out.mkdir(parents=True, exist_ok=True)
    server = serve()
    url = f'http://127.0.0.1:{server.server_port}/dev/components'
    problems = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for theme in THEMES:
            for screen in SCREENS:
                problems += render(browser, url, out, theme, screen)
        browser.close()
    text = summary(out, problems)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as f:
            f.write(text)
    print(text)
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
