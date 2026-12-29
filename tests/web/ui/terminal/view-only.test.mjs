import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const {parseMode, placeGrid} = await ui('terminal/view-only-model.js');
const {watchTerminal} = await ui('terminal/view-only.js');

test('reads the mode, and leaves what it does not know alone', () => {
  assert.deepEqual(parseMode('view-only;200;50'), {cols: 200, rows: 50});
  assert.equal(parseMode('live'), null);
  for (const bad of ['', 'view-only', 'view-only;0;50', 'view-only;1;x', 'other'])
    assert.equal(parseMode(bad), undefined);
});

test('scales down to fit, never up, and keeps the bottom in view below half size', () => {
  assert.deepEqual(placeGrid({width: 800, height: 600}, {width: 1000, height: 600}), {scale: 0.8, top: 0});
  assert.deepEqual(placeGrid({width: 2000, height: 900}, {width: 1000, height: 600}), {scale: 1, top: 0});
  assert.deepEqual(placeGrid({width: 380, height: 300}, {width: 1600, height: 800}), {scale: 0.5, top: -100});
  assert.deepEqual(placeGrid({width: 0, height: 0}, {width: 1600, height: 800}), {scale: 1, top: 0});
});

function setup() {
  const later = [],
    calls = [],
    listeners = {};
  const box = {clientWidth: 400, clientHeight: 300, style: {}};
  const element = {
    parentElement: box,
    style: {},
    querySelector: () => ({offsetWidth: term.cols * 8, offsetHeight: term.rows * 16}),
  };
  const node = () => ({
    style: {setProperty() {}},
    setAttribute() {},
    append() {},
    attachShadow: () => node(),
    remove() {
      calls.push('label gone');
    },
  });
  let osc, resized;
  const term = {
    cols: 50,
    rows: 18,
    element,
    options: {},
    parser: {
      registerOscHandler: (id, f) => {
        assert.equal(id, 7075);
        osc = f;
      },
    },
    onResize: (f) => {
      resized = f;
    },
    resize(cols, rows) {
      Object.assign(term, {cols, rows});
      calls.push(`${cols}x${rows}`);
      resized();
    },
    fit() {
      term.resize(50, 18);
    },
    input: (data) => calls.push(data),
  };
  globalThis.document = {documentElement: {}};
  globalThis.getComputedStyle = () => ({getPropertyValue: () => ''});
  const win = {
    document: {
      createElement: node,
      body: node(),
      addEventListener: (t, f) => {
        listeners[t] = f;
      },
    },
    setTimeout: (f) => later.push(f),
    ResizeObserver: class {
      observe() {}
    },
  };
  watchTerminal(term, win);
  const run = () => {
    while (later.length) later.shift()();
  };
  return {
    term,
    calls,
    listeners,
    run,
    tell: (data) => {
      osc(data);
      run();
    },
  };
}

test('draws the session size while view-only, also after the page fits itself, and fits again when live', () => {
  const t = setup();
  t.tell('view-only;100;30');
  assert.deepEqual([t.term.cols, t.term.rows, t.term.element.style.transform], [100, 30, 'translateY(0px) scale(0.5)']);
  t.term.fit();
  t.run();
  assert.deepEqual([t.term.cols, t.term.rows], [100, 30]);
  t.tell('live');
  assert.deepEqual([t.term.cols, t.term.rows, t.term.element.style.transform], [50, 18, '']);
  assert.ok(t.calls.includes('label gone'));
  assert.equal(t.calls.at(-1), '\x1b]7075;ready\x07'); // after the resize
});

test('a tap or a scroll wakes a view-only terminal once, and does nothing in a live one', () => {
  const t = setup();
  t.listeners.pointerdown();
  assert.deepEqual(t.calls, []);
  t.tell('view-only;100;30');
  t.calls.length = 0;
  t.listeners.pointerdown();
  t.listeners.wheel();
  assert.deepEqual(t.calls, ['\x1b]7075;wake\x07']);
});
