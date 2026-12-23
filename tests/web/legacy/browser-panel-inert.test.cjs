const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../../../app/web/legacy/browser-panel.js'), 'utf8');

// Runs the panel script against a stub DOM; the script's click handlers are the user's buttons.
function setup({classes = []} = {}) {
  const els = {};
  const el = (id) => els[id] ||= {id, hidden: true, textContent: '', attrs: {}, prepend() {}, append() {}, querySelector: () => el('rows'),
    getAttribute(k) { return this.attrs[k] ?? null; }, removeAttribute(k) { delete this.attrs[k]; }, set src(v) { this.attrs.src = v; }};
  const term = {inert: false, blurred: 0, blur() { this.blurred++; document.activeElement = null; }};
  const cls = new Set(classes);
  const document = {activeElement: term, body: {classList: {contains: (c) => cls.has(c)}},
    getElementById: (id) => el(id), createElement: () => el('x'), visibilityState: 'hidden', hasFocus: () => false};
  let focused = 0;
  const ctx = {document, term, focusTerminal: () => { if (!term.inert) focused++; }, crypto: {randomUUID: () => 'v'},
    fetch: async () => ({ok: true, json: async () => ({})}), api: async () => ({ok: false}), setInterval() {}, window: {}, Date};
  vm.runInNewContext(source, ctx);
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
