import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const {releaseWhenHidden} = await ui('terminal/hidden-release.js');

function setup({graceMs = 1000, hidden = false} = {}) {
  const target = () => {
    const handlers = {};
    return {
      handlers,
      addEventListener: (t, f) => {
        handlers[t] = f;
      },
      removeEventListener: (t) => {
        delete handlers[t];
      },
    };
  };
  const doc = {...target(), visibilityState: hidden ? 'hidden' : 'visible'};
  const win = target();
  const timers = new Map();
  let id = 0;
  const calls = [];
  const handle = releaseWhenHidden({
    graceMs,
    doc,
    win,
    release: () => calls.push('release'),
    restore: () => calls.push('restore'),
    setTimer: (fn) => {
      timers.set(++id, fn);
      return id;
    },
    clearTimer: (t) => timers.delete(t),
  });
  const show = (state) => {
    doc.visibilityState = state;
    doc.handlers.visibilitychange();
  };
  const fire = () => {
    const fns = [...timers.values()];
    timers.clear();
    fns.forEach((fn) => fn());
  };
  return {doc, win, timers, calls, handle, show, fire};
}

test('releases once the page has been hidden for the grace, and restores when shown', () => {
  const t = setup();
  t.show('hidden');
  assert.deepEqual(t.calls, []);
  t.fire();
  assert.deepEqual(t.calls, ['release']);
  assert.equal(t.handle.released(), true);
  t.show('visible');
  assert.deepEqual(t.calls, ['release', 'restore']);
  assert.equal(t.handle.released(), false);
});

test('a page shown again within the grace keeps its terminals', () => {
  const t = setup();
  t.show('hidden');
  t.show('visible');
  assert.equal(t.timers.size, 0);
  assert.deepEqual(t.calls, []);
});

test('a zero grace releases at once, and pagehide always does', () => {
  const phone = setup({graceMs: 0});
  phone.show('hidden');
  assert.deepEqual(phone.calls, ['release']);
  const desktop = setup();
  desktop.win.handlers.pagehide();
  desktop.win.handlers.pagehide();
  assert.deepEqual(desktop.calls, ['release']);
  desktop.doc.visibilityState = 'visible';
  desktop.win.handlers.pageshow();
  assert.deepEqual(desktop.calls, ['release', 'restore']);
});

test('a page that starts hidden waits for the grace too', () => {
  const t = setup({hidden: true});
  assert.equal(t.timers.size, 1);
  t.fire();
  assert.deepEqual(t.calls, ['release']);
});

test('dispose stops the timer and the listeners', () => {
  const t = setup();
  t.show('hidden');
  t.handle.dispose();
  assert.equal(t.timers.size, 0);
  assert.deepEqual(Object.keys(t.doc.handlers), []);
  assert.deepEqual(Object.keys(t.win.handlers), []);
  assert.deepEqual(t.calls, []);
});
