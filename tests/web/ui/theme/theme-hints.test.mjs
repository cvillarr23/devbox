import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const {resolve, themeHint, modeHint} = await ui('theme/theme-model.js');

const hints = (look, os) => {
  const shown = resolve(look, os);
  return {shown, theme: themeHint(look, shown), mode: modeHint(look, shown)};
};

test('Graphite following the system names the OS contrast setting while it asks for more contrast', () => {
  const h = hints({theme: 'graphite', mode: 'system'}, {dark: false, moreContrast: true});
  assert.equal(h.shown.theme, 'hc');
  assert.match(h.theme, /system asks for more contrast.*High contrast applies instead of Graphite/);
  assert.match(h.mode, /contrast setting is overriding this choice/);
  assert.doesNotMatch(h.mode, /^Fixed/);
});

test('without the OS asking for contrast the hints describe the chosen theme', () => {
  const h = hints({theme: 'graphite', mode: 'system'}, {dark: true, moreContrast: false});
  assert.equal(h.theme, 'Each theme says which modes it has. Graphite: light and dark.');
  assert.equal(h.mode, 'Follows the system, which is dark now. Turn off Follow system to pick one.');
});

test('a user who picked High contrast is told it is fixed, not overridden', () => {
  const h = hints({theme: 'hc', mode: 'system'}, {dark: false, moreContrast: true});
  assert.equal(h.mode, 'Fixed: High contrast has a dark mode only.');
});
