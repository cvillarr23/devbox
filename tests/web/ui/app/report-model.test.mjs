import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {ui, WEB} from '../_load.mjs';

const R = await ui('app/report-model.js');

test('sessions and errors start unchecked unless one session was picked', () => {
  assert.deepEqual(R.initialState().selected, ['version', 'doctor', 'environment']);
  const picked = R.initialState('acme');
  assert.equal(picked.session, 'acme');
  assert.deepEqual(picked.selected, ['version', 'doctor', 'environment', 'sessions', 'errors']);
});

test('toggling a section keeps the report layout order', () => {
  assert.deepEqual(R.withSection(['version', 'doctor'], 'errors', true), ['version', 'doctor', 'errors']);
  assert.deepEqual(R.withSection(['version', 'doctor', 'errors'], 'doctor', false), ['version', 'errors']);
});

test('the request asks the server for exactly the chosen sections', () => {
  const s = R.initialState('acme');
  s.names = true;
  s.title = 'it broke';
  assert.deepEqual(R.requestBody(s), {sections: s.selected, session: 'acme', names: true, title: 'it broke'});
});

test('the full report goes on the clipboard only when the link carries a summary', () => {
  assert.equal(R.needsClipboard({body: 'x', full: null}), false);
  assert.equal(R.needsClipboard({body: 'x', full: 'long'}), true);
});

test('the section ids match the server report layout', () => {
  const src = fs.readFileSync(WEB + '../devbox/install/report.py', 'utf8');
  const listed = /SECTIONS = \(([^)]*)\)/
    .exec(src)[1]
    .split(',')
    .map((s) => s.trim().replace(/'/g, ''));
  assert.deepEqual(R.ALL, listed);
});
