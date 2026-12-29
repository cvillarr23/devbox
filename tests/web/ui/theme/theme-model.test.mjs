// Themes, their declared modes, the migration of the single stored theme from before modes, and the
// data-theme / data-mode pair boot.js applies.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const {THEMES, themeOf, themeText, setThemes, canFollow, stored, resolve} = await ui('theme/theme-model.js');
const OS_LIGHT = {dark: false, moreContrast: false};
const OS_DARK = {dark: true, moreContrast: false};

test('every theme declares light, dark or both', () => {
  for (const t of THEMES) {
    assert.ok(t.modes.length >= 1 && t.modes.every((m) => m === 'light' || m === 'dark'), t.id);
  }
  assert.deepEqual(
    THEMES.map((t) => t.id),
    ['graphite', 'grove', 'hc'],
  );
});

test('only a two-mode theme can follow the system', () => {
  assert.equal(canFollow('graphite'), true);
  assert.equal(canFollow('grove'), true);
  assert.equal(canFollow('hc'), false);
});

test('the stored choices from before modes migrate', () => {
  assert.deepEqual(stored('system'), {theme: 'graphite', mode: 'system'});
  assert.deepEqual(stored('light'), {theme: 'graphite', mode: 'light'});
  assert.deepEqual(stored('dark'), {theme: 'graphite', mode: 'dark'});
  assert.deepEqual(stored('hc'), {theme: 'hc', mode: 'system'});
  assert.deepEqual(stored('grove'), {theme: 'grove', mode: 'system'});
});

test('a mode set since modes shipped wins over a theme saved before them', () => {
  assert.deepEqual(stored('system', 'dark'), {theme: 'graphite', mode: 'dark'});
  assert.deepEqual(stored('light', 'system'), {theme: 'graphite', mode: 'system'});
  assert.deepEqual(stored('dark', null), {theme: 'graphite', mode: 'dark'});
});

test('a stored theme keeps its stored mode, and an unknown theme is no choice', () => {
  assert.deepEqual(stored('grove', 'light'), {theme: 'grove', mode: 'light'});
  assert.deepEqual(stored('grove', 'sepia'), {theme: 'grove', mode: 'system'});
  assert.equal(stored('solarized', 'dark'), null);
  assert.equal(stored(null, null), null);
});

test('a two-mode theme follows the OS or its pinned mode', () => {
  assert.deepEqual(resolve({theme: 'grove', mode: 'system'}, OS_DARK), {theme: 'grove', mode: 'dark'});
  assert.deepEqual(resolve({theme: 'grove', mode: 'system'}, OS_LIGHT), {theme: 'grove', mode: 'light'});
  assert.deepEqual(resolve({theme: 'graphite', mode: 'light'}, OS_DARK), {theme: 'graphite', mode: 'light'});
});

test('a one-mode theme is always its mode, whatever is stored', () => {
  for (const mode of ['system', 'light', 'dark']) {
    for (const os of [OS_LIGHT, OS_DARK])
      assert.deepEqual(resolve({theme: 'hc', mode}, os), {theme: 'hc', mode: 'dark'});
  }
});

test('Graphite following the OS turns to High contrast when the OS asks for more contrast', () => {
  const more = {dark: false, moreContrast: true};
  assert.deepEqual(resolve({theme: 'graphite', mode: 'system'}, more), {theme: 'hc', mode: 'dark'});
  assert.deepEqual(resolve({theme: 'graphite', mode: 'light'}, more), {theme: 'graphite', mode: 'light'});
  assert.deepEqual(resolve({theme: 'grove', mode: 'system'}, more), {theme: 'grove', mode: 'light'});
});

test('the built-in list is the manifest file, Graphite first', async () => {
  const {readFileSync} = await import('node:fs');
  const {WEB} = await import('../_load.mjs');
  const manifest = JSON.parse(readFileSync(WEB + 'ui/theme/themes/themes.json', 'utf8')).themes;
  assert.deepEqual(THEMES, manifest);
  assert.equal(manifest[0].id, 'graphite');
  for (const t of manifest.slice(1)) assert.ok(t.file, `${t.id} has a file`);
});

test('a theme added to the list is usable with no other change, and shows its custom tag', () => {
  const before = [...THEMES];
  try {
    setThemes([...before, {id: 'sunset', label: 'Sunset', modes: ['light'], custom: true}]);
    assert.deepEqual(stored('sunset'), {theme: 'sunset', mode: 'system'});
    assert.deepEqual(resolve({theme: 'sunset', mode: 'dark'}, OS_DARK), {theme: 'sunset', mode: 'light'});
    assert.equal(themeText(themeOf('sunset')), 'Sunset · light only · custom');
    assert.equal(themeText(themeOf('grove')), 'Grove · light and dark');
  } finally {
    setThemes(before);
  }
});

test('a theme with no contrastFallback keeps itself when the OS asks for more contrast', () => {
  assert.deepEqual(resolve({theme: 'grove', mode: 'system'}, {dark: false, moreContrast: true}), {
    theme: 'grove',
    mode: 'light',
  });
  assert.equal(themeOf('graphite').contrastFallback, 'hc');
});

test('an id missing from the list stores as nothing, so the gateway default or Graphite applies', () => {
  assert.equal(stored('removed-theme'), null);
});
