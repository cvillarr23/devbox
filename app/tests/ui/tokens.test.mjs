// WCAG contrast of every foreground/background token pair the components use, in each theme:
// AA (4.5:1 text, 3:1 focus ring) in light and dark, and AAA (7:1) for body text in high contrast.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const CSS = readFileSync(new URL('../../web/ui/tokens.css', import.meta.url), 'utf8');

// The custom properties declared in the first rule whose selector is SELECTOR.
function block(selector) {
  const at = CSS.indexOf(selector + ' {');
  assert.ok(at >= 0, `tokens.css has no ${selector} rule`);
  const body = CSS.slice(CSS.indexOf('{', at) + 1, CSS.indexOf('}', at));
  return Object.fromEntries([...body.matchAll(/(--[\w-]+):\s*([^;]+);/g)].map((m) => [m[1], m[2].trim()]));
}

const light = block(':root');

// The Grove overrides inside its prefers-color-scheme: dark rule.
function groveDark() {
  const at = CSS.indexOf('@media (prefers-color-scheme: dark) { :root[data-theme="grove"]');
  assert.ok(at >= 0, 'tokens.css has no dark Grove rule');
  const body = CSS.slice(CSS.indexOf('{', CSS.indexOf('{', at) + 1) + 1, CSS.indexOf('} }', at));
  return Object.fromEntries([...body.matchAll(/(--[\w-]+):\s*([^;]+);/g)].map((m) => [m[1], m[2].trim()]));
}
const THEMES = {light, dark: {...light, ...block(':root[data-theme="dark"]')}, hc: {...light, ...block(':root[data-theme="hc"]')},
  grove: {...light, ...block(':root[data-theme="grove"]')}, 'grove dark': {...light, ...groveDark()}};

function luminance(hex) {
  const v = hex.replace('#', '');
  const full = v.length === 3 ? [...v].map((c) => c + c).join('') : v;
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(full.slice(i, i + 2), 16) / 255)
    .map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function ratio(a, b) {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

const color = (theme, v) => (v.startsWith('#') ? v : theme[v]);

const SURFACES = ['--bg', '--surface', '--surface-2'];
const STATES = ['--waiting', '--done', '--bad', '--merged'];

// [foreground, background, minimum] for one theme; `body` is the body-text minimum.
function pairs(body) {
  return [
    ...['--fg', '--muted'].flatMap((fg) => SURFACES.map((bg) => [fg, bg, body])),
    ['--accent-fg', '--accent', 4.5],
    ['--accent', '--surface', 4.5], ['--accent', '--bg', 4.5], ['--accent', '--accent-soft', 4.5],
    ...STATES.flatMap((s) => [[s, s + '-soft', 4.5], [s, '--surface', 4.5], [s, '--surface-2', 4.5]]),
    ['--bad-fg', '--bad', 4.5],
    ['--fg', '--accent-soft', 4.5],
    ['--term-fg', '--term-bg', body],
    ['--focus', '--bg', 3], ['--focus', '--surface', 3],
  ];
}

for (const [name, theme] of Object.entries(THEMES)) {
  test(`${name} theme token pairs meet WCAG`, () => {
    const failing = pairs(name === 'hc' ? 7 : 4.5)
      .map(([fg, bg, min]) => [fg, bg, min, ratio(color(theme, fg), color(theme, bg))])
      .filter(([, , min, r]) => r < min)
      .map(([fg, bg, min, r]) => `${fg} on ${bg}: ${r.toFixed(2)} < ${min}`);
    assert.deepEqual(failing, []);
  });
}

test('the dark theme also applies under prefers-color-scheme with no chosen theme', () => {
  const media = CSS.slice(CSS.indexOf('@media (prefers-color-scheme: dark)'));
  const os = Object.fromEntries([...media.slice(0, media.indexOf('} }')).matchAll(/(--[\w-]+):\s*([^;]+);/g)].map((m) => [m[1], m[2].trim()]));
  assert.deepEqual(os, block(':root[data-theme="dark"]'));
});
