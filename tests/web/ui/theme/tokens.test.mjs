// WCAG contrast of every foreground/background token pair the components use, in each theme and each
// mode it declares in theme-model.js: AA (4.5:1 text, 3:1 focus ring), and AAA (7:1) for body text in
// high contrast.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {ui} from '../_load.mjs';

const THEME_DIR = new URL('../../../../app/web/ui/theme/', import.meta.url);
const {THEMES} = await ui('theme/theme-model.js');
// tokens.css (Graphite) then each theme's own file from themes.json: the order the page loads them in.
const CSS =
  readFileSync(new URL('tokens.css', THEME_DIR), 'utf8') +
  '\n' +
  THEMES.filter((t) => t.file)
    .map((t) => readFileSync(new URL('themes/' + t.file, THEME_DIR), 'utf8'))
    .join('\n');

// The custom properties declared in the first rule whose selector is SELECTOR.
function block(selector) {
  const at = CSS.indexOf(selector + ' {');
  assert.ok(at >= 0, `theme CSS has no ${selector} rule`);
  const body = CSS.slice(CSS.indexOf('{', at) + 1, CSS.indexOf('}', at));
  return Object.fromEntries([...body.matchAll(/(--[\w-]+):\s*([^;]+);/g)].map((m) => [m[1], m[2].trim()]));
}

// The rules that apply, in cascade order, with boot.js's data-theme and data-mode on the root.
function rules(theme, mode) {
  const own = theme.id === 'graphite' ? [] : [`:root[data-theme="${theme.id}"]`];
  const twoModeDark = theme.modes.length === 2 && mode === 'dark' && theme.id !== 'graphite';
  return [
    ':root',
    ...(mode === 'dark' ? [':root[data-mode="dark"]'] : []),
    ...own,
    ...(twoModeDark ? [`:root[data-theme="${theme.id}"][data-mode="dark"]`] : []),
  ];
}

const tokens = (theme, mode) => Object.assign({}, ...rules(theme, mode).map(block));
const PAIRS = THEMES.flatMap((theme) => theme.modes.map((mode) => [theme, mode]));

function luminance(hex) {
  const v = hex.replace('#', '');
  const full = v.length === 3 ? [...v].map((c) => c + c).join('') : v;
  const [r, g, b] = [0, 2, 4]
    .map((i) => parseInt(full.slice(i, i + 2), 16) / 255)
    .map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function ratio(a, b) {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

const color = (theme, v) => (v.startsWith('#') ? v : theme[v]);

const SURFACES = ['--bg', '--surface', '--surface-2'];
const STATES = ['--waiting', '--done', '--bad', '--merged', '--soon'];

// [foreground, background, minimum] for one theme; `body` is the body-text minimum.
function pairs(body) {
  return [
    ...['--fg', '--muted'].flatMap((fg) => SURFACES.map((bg) => [fg, bg, body])),
    ['--accent-fg', '--accent', 4.5],
    ['--accent', '--surface', 4.5],
    ['--accent', '--bg', 4.5],
    ['--accent', '--accent-soft', 4.5],
    ...STATES.flatMap((s) => [
      [s, s + '-soft', 4.5],
      [s, '--surface', 4.5],
      [s, '--surface-2', 4.5],
    ]),
    ['--bad-fg', '--bad', 4.5],
    ['--fg', '--accent-soft', 4.5],
    ['--term-fg', '--term-bg', body],
    ['--focus', '--bg', 3],
    ['--focus', '--surface', 3],
  ];
}

for (const [theme, mode] of PAIRS) {
  test(`${theme.label} ${mode} token pairs meet WCAG`, () => {
    const values = tokens(theme, mode);
    const failing = pairs(theme.id === 'hc' ? 7 : 4.5)
      .map(([fg, bg, min]) => [fg, bg, min, ratio(color(values, fg), color(values, bg))])
      .filter(([, , min, r]) => r < min)
      .map(([fg, bg, min, r]) => `${fg} on ${bg}: ${r.toFixed(2)} < ${min}`);
    assert.deepEqual(failing, []);
  });
}

test('a two-mode theme overrides every colour in its dark rule, so none of Graphite dark shows through', () => {
  const colours = Object.keys(block(':root[data-mode="dark"]'));
  for (const theme of THEMES.filter((t) => t.modes.length === 2 && t.id !== 'graphite')) {
    assert.deepEqual(
      colours.filter((k) => !(k in block(`:root[data-theme="${theme.id}"][data-mode="dark"]`))),
      [],
      theme.id,
    );
  }
});

test('before boot.js sets data-mode, a dark OS gets Graphite dark', () => {
  const media = CSS.match(/@media \(prefers-color-scheme: dark\) \{\s*:root:not\(\[data-mode\]\)[^}]*\}/);
  assert.ok(media);
  const os = Object.fromEntries([...media[0].matchAll(/(--[\w-]+):\s*([^;]+);/g)].map((m) => [m[1], m[2].trim()]));
  assert.deepEqual(os, block(':root[data-mode="dark"]'));
});
