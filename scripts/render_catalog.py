#!/usr/bin/env python3
"""Render /dev/components to PNGs with headless Chromium (no devbox server, no login).

Usage: scripts/render_catalog.py [OUT_DIR] [--jobs N]   (default: catalog-screenshots)

One shot per fixture state (.cat-state), theme and screen (themes/themes.json: light, dark, grove,
grove dark, high contrast; desktop 1280x800, phone 390x844), named
catalog-<group>--<state>--<theme>--<screen>.png. Pages run in parallel up to --jobs (default: the
CPU count). Exits 1 if the page logs a console error or a fixture fails to render or shoot, but the
CI job that runs it is not a merge gate. Needs `pip install playwright`.
"""
import argparse
import asyncio
import http.server
import json
import mimetypes
import os
import re
import sys
import threading
from dataclasses import dataclass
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


@dataclass(frozen=True)
class CatalogState:
    group_index: int
    state_index: int
    group: str
    state: str


SHOOT_CSS = """
body.cat-shooting #catalog > .dx-topbar,
body.cat-shooting #catalog > .cat-controls,
body.cat-shooting .cat-group > header,
body.cat-shooting .cat-group:not(.cat-shoot-group),
body.cat-shooting .cat-state:not(.cat-shoot-state) { display: none !important; }
"""

ENUMERATE_JS = """
() => [...document.querySelectorAll('.cat-group')].flatMap((group, groupIndex) => {
  const heading = group.querySelector('header h2');
  const label = group.id || (heading && heading.textContent.trim()) || `group-${groupIndex + 1}`;
  return [...group.querySelectorAll('.cat-state')].map((state, stateIndex) => ({
    group_index: groupIndex,
    state_index: stateIndex,
    group: label,
    state: (state.querySelector(':scope > small')?.textContent || '').trim(),
  }));
})
"""

PREPARE_SHOT_JS = """
async ([groupIndex, stateIndex]) => {
  document.body.classList.add('cat-shooting');
  for (const el of document.querySelectorAll('.cat-shoot-group, .cat-shoot-state'))
    el.classList.remove('cat-shoot-group', 'cat-shoot-state');
  const group = document.querySelectorAll('.cat-group')[groupIndex];
  const state = group && group.querySelectorAll('.cat-state')[stateIndex];
  if (!state) return null;
  group.classList.add('cat-shoot-group');
  state.classList.add('cat-shoot-state');
  if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
  window.scrollTo(0, 0);
  // The graph's SVG edge tiles can differ if shot before their first paint after display: none.
  if (state.querySelector('.dx-gcanvas')) await new Promise(requestAnimationFrame);

  const clippedByAncestors = (node, rect) => {
    let {left, top, right, bottom} = rect;
    for (let a = node.parentElement; a && a !== document.documentElement; a = a.parentElement) {
      const style = getComputedStyle(a);
      const clipX = style.overflowX !== 'visible';
      const clipY = style.overflowY !== 'visible';
      if (!clipX && !clipY) continue;
      const box = a.getBoundingClientRect();
      if (clipX) {
        left = Math.max(left, box.left);
        right = Math.min(right, box.right);
      }
      if (clipY) {
        top = Math.max(top, box.top);
        bottom = Math.min(bottom, box.bottom);
      }
      if (right <= left || bottom <= top) return null;
    }
    return {left, top, right, bottom};
  };
  const box = state.getBoundingClientRect();
  const union = {left: box.left, top: box.top, right: box.right, bottom: box.bottom};
  for (const node of state.querySelectorAll('*')) {
    if (!node.getClientRects().length) continue;
    const own = node.getBoundingClientRect();
    if (own.left >= union.left && own.right <= union.right && own.top >= union.top && own.bottom <= union.bottom)
      continue;
    if (getComputedStyle(node).visibility === 'hidden') continue;
    const rect = clippedByAncestors(node, own);
    if (!rect) continue;
    union.left = Math.min(union.left, rect.left);
    union.top = Math.min(union.top, rect.top);
    union.right = Math.max(union.right, rect.right);
    union.bottom = Math.max(union.bottom, rect.bottom);
  }
  return {
    rect: {
      x: union.left + scrollX,
      y: union.top + scrollY,
      width: union.right - union.left,
      height: union.bottom - union.top,
    },
    errors: [...state.querySelectorAll('.cat-err')].map((el) => el.innerText),
  };
}
"""


def slug(text):
    return re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-') or 'x'


def shot_stem(group, state, theme, screen):
    return f'catalog-{slug(group)}--{slug(state)}--{theme}--{screen}'


def shot_name(group, state, theme, screen, ordinal=1):
    suffix = '' if ordinal == 1 else f'-{ordinal}'
    return shot_stem(group, state, theme, screen) + suffix + '.png'


def named_states(states, theme, screen):
    """Pair each state with its file name; states whose slugs collide get -2, -3, ... in catalog order."""
    counts = {}
    named = []
    for state in states:
        stem = shot_stem(state.group, state.state, theme, screen)
        counts[stem] = counts.get(stem, 0) + 1
        named.append((state, shot_name(state.group, state.state, theme, screen, counts[stem])))
    return named


def catalog_html():
    """catalog.html with the import map in place, as server.page() serves it."""
    importmap = '<script type="importmap">' + (WEB / 'ui/importmap.json').read_text().strip() + '</script>'
    themes = f'<script>window.devboxThemes={json.dumps(MANIFEST)};</script>'
    return (WEB / 'pages/catalog/catalog.html').read_text().replace(IMPORT_MAP_MARKER, importmap).replace('</head>', themes + '</head>', 1)


def themes_css():
    """The theme files in manifest order, as the gateway's /themes.css serves them."""
    return '\n'.join((THEME_DIR / t['file']).read_text() for t in MANIFEST if t.get('file'))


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


async def _new_context(browser, theme, screen):
    viewport, density, _ = SCREENS[screen]
    theme_id, mode = THEMES[theme]
    context = await browser.new_context(
        viewport=viewport, reduced_motion='reduce', locale='en-US', timezone_id='UTC')
    await context.add_init_script(
        f"localStorage.setItem('devbox.theme', {json.dumps(theme_id)});"
        f" localStorage.setItem('devbox.mode', {json.dumps(mode)});"
        f" localStorage.setItem('devbox.density', {json.dumps(density)});"
        " window.setInterval = () => 0; window.clearInterval = () => {};")
    return context


def _watch_page(page, problems):
    page.on('console', lambda m: m.type == 'error' and problems.append(f'console: {m.text}'))
    page.on('pageerror', lambda e: problems.append(f'page error: {e}'))
    page.on('requestfailed', lambda r: problems.append(f'request failed: {r.url}'))
    page.on('response', lambda r: r.status >= 400 and problems.append(f'{r.status}: {r.url}'))


async def _prepare_page(page, screen):
    _, _, width = SCREENS[screen]
    # Set the width directly: clicking the catalog's Width control would close the open-menu fixture.
    await page.evaluate("w => document.querySelector('.cat-main').style.setProperty('--cat-w', w)", width)
    await page.evaluate('() => document.fonts.ready')
    await page.add_style_tag(content=SHOOT_CSS)


async def _catalog_states(page):
    rows = await page.evaluate(ENUMERATE_JS)
    return [CatalogState(**row) for row in rows]


async def _loose_fixture_errors(page):
    rows = await page.evaluate(
        "() => [...document.querySelectorAll('.cat-err')]"
        ".filter((el) => !el.closest('.cat-state')).map((el) => el.innerText)")
    return [f'fixture: {row}' for row in rows]


def _first_line(error):
    return str(error).splitlines()[0] or type(error).__name__


async def _shoot_state(page, out, state, name):
    try:
        shot = await page.evaluate(PREPARE_SHOT_JS, [state.group_index, state.state_index])
        if not shot:
            return False, [f'{name}: state not found']
        await _capture(page, shot, out / name)
        return True, [f'{name}: fixture: {error}' for error in shot['errors']]
    except Exception as e:
        return False, [f'{name}: {_first_line(e)}']


async def _capture(page, shot, path):
    # full_page lets clip reach past the viewport for states taller than it.
    await page.screenshot(
        path=str(path), clip=shot['rect'], full_page=True, animations='disabled', caret='hide')


async def _shoot_page(browser, url, out, theme, screen, slots):
    async with slots:
        context = await _new_context(browser, theme, screen)
        page_problems = []
        shots = 0
        try:
            page = await context.new_page()
            _watch_page(page, page_problems)
            await page.goto(url)
            await page.wait_for_selector('.cat-group', timeout=15000)
            await _prepare_page(page, screen)
            page_problems += await _loose_fixture_errors(page)
            states = await _catalog_states(page)
            named = named_states(states, theme, screen)
            problems = []
            if not named:
                problems.append(f'{theme}/{screen}: no .cat-state found')
            for state, name in named:
                written, found = await _shoot_state(page, out, state, name)
                shots += int(written)
                problems += found
            problems += [f'{theme}/{screen}: {p}' for p in page_problems]
            return (theme, screen), shots, problems
        except Exception as e:
            return (theme, screen), shots, [f'{theme}/{screen}: {_first_line(e)}'] + page_problems
        finally:
            await context.close()


async def _render_all(out, jobs):
    from playwright.async_api import async_playwright
    server = serve()
    url = f'http://127.0.0.1:{server.server_port}/dev/components'
    slots = asyncio.Semaphore(jobs)
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            try:
                results = await asyncio.gather(*[
                    _shoot_page(browser, url, out, theme, screen, slots)
                    for theme in THEMES
                    for screen in SCREENS
                ])
            finally:
                await browser.close()
    finally:
        server.shutdown()
        server.server_close()
    counts, problems = {}, []
    for key, count, found in results:
        counts[key] = count
        problems += found
    return counts, problems


def summary(counts, problems):
    lines = [
        '### /dev/components screenshots',
        '',
        'One shot per fixture state, theme and screen: '
        '`catalog-<group>--<state>--<theme>--<screen>.png`.',
        '',
        '| Theme | Desktop 1280x800 | Phone 390x844 |',
        '|---|---|---|',
    ]
    lines += [
        f'| {t} | {counts.get((t, "desktop"), 0)} shots | {counts.get((t, "phone"), 0)} shots |'
        for t in THEMES
    ]
    lines += ['', f'{sum(counts.values())} shots. Download the `ui-catalog-screenshots` artifact below.']
    if problems:
        lines += ['', '**Problems**', ''] + [f'- {p}' for p in problems]
    return '\n'.join(lines) + '\n'


def _parse_args(argv):
    default_jobs = min(os.cpu_count() or 1, len(THEMES) * len(SCREENS))
    parser = argparse.ArgumentParser(description='Render /dev/components to one PNG per state.')
    parser.add_argument('out', nargs='?', default='catalog-screenshots')
    parser.add_argument('--jobs', type=int, default=default_jobs, help='parallel pages (default: CPU count)')
    args = parser.parse_args(argv[1:])
    if args.jobs < 1:
        parser.error('--jobs must be at least 1')
    return args


def main(argv):
    args = _parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    counts, problems = asyncio.run(_render_all(out, args.jobs))
    text = summary(counts, problems)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as f:
            f.write(text)
    print(text)
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
