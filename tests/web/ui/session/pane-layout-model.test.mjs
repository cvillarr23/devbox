import {test} from 'node:test';
import assert from 'node:assert/strict';
import {
  layoutOf,
  readPrefs,
  paneWidths,
  dragWidth,
  keyStep,
  railDots,
  RAIL,
  SIDE,
  DOTS_W,
  TERM_MIN,
} from '../../../../app/web/ui/session/pane-layout-model.js';

const prefsOf = (o) => ({get: (k, d) => (k in o ? o[k] : d)});

test('the window width picks the layout at the issue breakpoints', () => {
  assert.deepEqual([380, 700, 701, 1099, 1100, 1439, 1440, 2560].map(layoutOf), [
    'phone',
    'phone',
    'drawer',
    'drawer',
    'dots',
    'dots',
    'wide',
    'wide',
  ]);
});

test('the rail is dots below wide, and at wide only once folded', () => {
  assert.equal(railDots('wide', false), false);
  assert.equal(railDots('wide', true), true);
  assert.equal(railDots('dots', false), true);
  assert.equal(railDots('drawer', false), true);
  assert.equal(railDots('phone', true), false);
});

test('wide gives the stored widths; dots narrows only the rail', () => {
  const base = {rail: 300, side: 400, railFolded: false, sideFolded: false, hasRail: true};
  assert.deepEqual(paneWidths({...base, viewport: 1600, layout: 'wide'}), {rail: 300, side: 400});
  assert.deepEqual(paneWidths({...base, viewport: 1200, layout: 'dots'}), {rail: DOTS_W, side: 400});
});

test('the drawer and the phone take the widgets out of the row; a worker page has no rail', () => {
  const base = {rail: 300, side: 400, railFolded: false, sideFolded: false};
  assert.deepEqual(paneWidths({...base, hasRail: true, viewport: 1000, layout: 'drawer'}), {rail: DOTS_W, side: 0});
  assert.deepEqual(paneWidths({...base, hasRail: true, viewport: 380, layout: 'phone'}), {rail: 0, side: 0});
  assert.deepEqual(paneWidths({...base, hasRail: false, viewport: 1600, layout: 'wide'}), {rail: 0, side: 400});
  assert.deepEqual(paneWidths({...base, hasRail: false, sideFolded: true, viewport: 1600, layout: 'wide'}), {
    rail: 0,
    side: 0,
  });
});

test('stored widths give way, rail first, so the terminal keeps its minimum', () => {
  const w = paneWidths({
    viewport: 1440,
    layout: 'wide',
    rail: 480,
    side: 700,
    railFolded: false,
    sideFolded: false,
    hasRail: true,
  });
  assert.deepEqual(w, {rail: 260, side: 700}); // the rail alone gives the 220px the terminal lacks
  assert.equal(1440 - w.rail - w.side, TERM_MIN);
  const both = paneWidths({
    viewport: 1200,
    layout: 'wide',
    rail: 480,
    side: 720,
    railFolded: false,
    sideFolded: false,
    hasRail: true,
  });
  assert.deepEqual(both, {rail: RAIL.min, side: 1200 - RAIL.min - TERM_MIN}); // then the widgets give the rest
  const tight = paneWidths({
    viewport: 1100,
    layout: 'dots',
    rail: 480,
    side: 720,
    railFolded: false,
    sideFolded: false,
    hasRail: true,
  });
  assert.ok(1100 - tight.rail - tight.side >= TERM_MIN);
  assert.ok(tight.side >= SIDE.min);
});

test('a drag clamps to the pane bounds and leaves the terminal its minimum', () => {
  assert.equal(dragWidth('rail', 100, 1600, 340), RAIL.min);
  assert.equal(dragWidth('rail', 900, 1600, 340), RAIL.max);
  assert.equal(dragWidth('rail', 333.4, 1600, 340), 333);
  assert.equal(dragWidth('side', 1600 - 500, 1600, 290), 500);
  assert.equal(dragWidth('side', 0, 1600, 290), SIDE.max);
  assert.equal(dragWidth('side', 0, 1100, 290), 1100 - 290 - TERM_MIN);
  assert.equal(dragWidth('side', 1590, 1600, 290), SIDE.min);
});

test('keys widen and narrow toward each splitter side; other keys are not handled', () => {
  assert.equal(keyStep('rail', 300, 'ArrowRight'), 316);
  assert.equal(keyStep('rail', 300, 'ArrowLeft'), 284);
  assert.equal(keyStep('side', 300, 'ArrowLeft'), 316);
  assert.equal(keyStep('side', SIDE.min, 'ArrowRight'), SIDE.min);
  assert.equal(keyStep('side', 300, 'End'), SIDE.max);
  assert.equal(keyStep('rail', 300, 'Home'), RAIL.min);
  assert.equal(keyStep('rail', 300, 'Enter'), null);
});

test('prefs keep the old sidebar keys and fall back on junk', () => {
  assert.deepEqual(readPrefs(prefsOf({})), {rail: RAIL.def, side: SIDE.def, railFolded: false, sideFolded: false});
  assert.deepEqual(readPrefs(prefsOf({width: 500, collapsed: true, railWidth: 260, railFolded: true})), {
    rail: 260,
    side: 500,
    railFolded: true,
    sideFolded: true,
  });
  assert.deepEqual(readPrefs(prefsOf({width: 'wide', railWidth: null, railFolded: 'yes'})), {
    rail: RAIL.def,
    side: SIDE.def,
    railFolded: false,
    sideFolded: false,
  });
  assert.equal(readPrefs(prefsOf({width: 5000})).side, SIDE.max);
});
