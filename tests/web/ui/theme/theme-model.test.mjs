// Themes, their declared modes, the migration of the single stored theme from before modes, and the
// data-theme / data-mode pair boot.js applies.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const {THEMES, canFollow, stored, resolve} = await ui('theme/theme-model.js');
const OS_LIGHT = {dark: false, moreContrast: false};
const OS_DARK = {dark: true, moreContrast: false};

test('every theme declares light, dark or both', () => {
  for (const t of THEMES) {
    assert.ok(t.modes.length >= 1 && t.modes.every((m) => m === 'light' || m === 'dark'), t.id);
  }
  assert.deepEqual(THEMES.map((t) => t.id), ['graphite', 'grove', 'hc']);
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
    for (const os of [OS_LIGHT, OS_DARK]) assert.deepEqual(resolve({theme: 'hc', mode}, os), {theme: 'hc', mode: 'dark'});
  }
});

test('Graphite following the OS turns to High contrast when the OS asks for more contrast', () => {
  const more = {dark: false, moreContrast: true};
  assert.deepEqual(resolve({theme: 'graphite', mode: 'system'}, more), {theme: 'hc', mode: 'dark'});
  assert.deepEqual(resolve({theme: 'graphite', mode: 'light'}, more), {theme: 'graphite', mode: 'light'});
  assert.deepEqual(resolve({theme: 'grove', mode: 'system'}, more), {theme: 'grove', mode: 'light'});
});
