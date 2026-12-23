import test from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const U = await ui('session/usage-model.js');

const at = '2026-01-01T00:00:00Z';
const t0 = Date.parse(at);

test('warm, cooling and cold against a 5 minute cache', () => {
  const u = {context: 123456, ttl: 300, last_at: at};
  assert.deepEqual([60, 200, 400].map((s) => U.describe(u, t0 + s * 1000).tone), ['good', 'warn', 'bad']);
  assert.equal(U.describe(u, t0 + 60000).text, '123k · warm');
});

test('a 1 hour cache stays warm longer', () => {
  assert.equal(U.describe({context: 5, ttl: 3600, last_at: at}, t0 + 1000 * 1200).tone, 'good');
});

test('no recorded lifetime shows only the age', () => {
  const d = U.describe({context: 2500000, ttl: null, last_at: at}, t0 + 90000);
  assert.equal(d.text, '2.5M · 1m');
  assert.equal(d.tone, 'muted');
});

test('no usage gives no chip', () => {
  assert.equal(U.describe(null, 0), null);
});
