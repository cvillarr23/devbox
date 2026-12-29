import test from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const {mount} = await ui('terminal/browser-panel.js');

// Mounts the panel against a stub DOM; its click handlers are the user's buttons.
function setup({classes = []} = {}) {
  const els = {};
  const el = (id) =>
    (els[id] ||= {
      id,
      hidden: true,
      textContent: '',
      attrs: {},
      prepend() {},
      append() {},
      getAttribute(k) {
        return this.attrs[k] ?? null;
      },
      removeAttribute(k) {
        delete this.attrs[k];
      },
      set src(v) {
        this.attrs.src = v;
      },
    });
  const term = {
    inert: false,
    blurred: 0,
    blur() {
      this.blurred++;
      globalThis.document.activeElement = null;
    },
  };
  const cls = new Set(classes);
  globalThis.document = {
    activeElement: term,
    body: {classList: {contains: (c) => cls.has(c)}},
    getElementById: (id) => el(id),
    createElement: () => el('x'),
    visibilityState: 'hidden',
    hasFocus: () => false,
  };
  globalThis.fetch = async () => ({ok: true, json: async () => ({})});
  let focused = 0;
  const realInterval = globalThis.setInterval;
  globalThis.setInterval = () => 0;
  try {
    mount({
      api: async () => ({ok: false}),
      term,
      focusTerminal: () => {
        if (!term.inert) focused++;
      },
    });
  } finally {
    globalThis.setInterval = realInterval;
  }
  return {els, term, cls, focusCount: () => focused};
}

test('opening the panel makes the terminal inert and takes focus out of it', async () => {
  const s = setup();
  await s.els['browser-toggle'].onclick();
  assert.equal(s.els['browser-panel'].hidden, false);
  assert.equal(s.term.inert, true);
  assert.equal(s.term.blurred, 1);
});

test('hiding the panel gives the terminal input back and focuses it', async () => {
  const s = setup();
  await s.els['browser-toggle'].onclick();
  s.els['browser-hide'].onclick();
  assert.equal(s.term.inert, false);
  assert.equal(s.focusCount(), 1);
});

test('hiding the panel on the Widgets tab leaves the terminal inert', async () => {
  const s = setup({classes: ['sv-widgets']});
  await s.els['browser-toggle'].onclick();
  s.els['browser-hide'].onclick();
  assert.equal(s.term.inert, true);
});

test('stopping the shared browser also restores the terminal', async () => {
  const s = setup();
  await s.els['browser-toggle'].onclick();
  await s.els['browser-stop'].onclick();
  assert.equal(s.term.inert, false);
});

test('the PM workspace keeps its own terminal state', async () => {
  const s = setup({classes: ['ws']});
  await s.els['browser-toggle'].onclick();
  assert.equal(s.term.inert, false);
});
