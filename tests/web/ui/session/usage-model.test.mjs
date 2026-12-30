import test from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const U = await ui('session/usage-model.js');

const at = '2026-01-01T00:00:00Z';
const t0 = Date.parse(at);

test('warm, cooling and cold against a 5 minute cache', () => {
  const u = {context: 123456, ttl: 300, last_at: at};
  assert.deepEqual(
    [60, 200, 400].map((s) => U.describe(u, t0 + s * 1000).tone),
    ['good', 'warn', 'bad'],
  );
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

test('a provider chip shows the model window, and a cost only when billed per token', () => {
  const u = {context: 92000, window: 1000000, cost: 0.414, billing: 'per_token', ttl: 300, last_at: at};
  assert.equal(U.describe(u, t0 + 60000).text, '92k / 1.0M · $0.41 · warm');
  assert.equal(U.amount({...u, billing: 'subscription'}), '92k / 1.0M');
  assert.equal(U.amount({context: 92000, billing: 'none'}), '92k');
  assert.match(U.describe(u, t0 + 60000).title, /^Context 92000 tokens of 1000000;/);
});

const totals = {input: 7300, output: 380, read: 3300, write_5m: 0, write_1h: 0};

test('a Claude session lists its cache writes and the cost estimate', () => {
  const rows = U.totalRows({totals: {...totals, write_5m: 1000, write_1h: 500}, cost: 0.5});
  assert.deepEqual(rows, [
    ['Input', '7k'],
    ['Output', '380'],
    ['Cache read', '3k'],
    ['Cache write', '2k'],
    ['Cost (estimate)', '$0.50'],
  ]);
  assert.deepEqual(U.totalRows({totals, cost: null}).at(-1), ['Cost (estimate)', 'unknown model']);
});

test('a Codex session has no cache write row, and a cost only when billed per token', () => {
  const codex = {agent: 'codex', totals, cost: null};
  assert.deepEqual(U.totalRows(codex), [
    ['Input', '7k'],
    ['Output', '380'],
    ['Cache read', '3k'],
  ]);
  assert.deepEqual(U.totalRows({...codex, billing: 'per_token', cost: 0.41}).at(-1), ['Cost (estimate)', '$0.41']);
});

test('a Pi session shows cache writes and its recorded cost', () => {
  const pi = {
    agent: 'pi',
    totals: {...totals, write_5m: 1000, write_1h: 500},
    cost: 0.123,
    billing: 'per_token',
    context: 1400,
    last_at: at,
  };
  assert.deepEqual(U.totalRows(pi), [
    ['Input', '7k'],
    ['Output', '380'],
    ['Cache read', '3k'],
    ['Cache write', '2k'],
    ['Cost', '$0.12'],
  ]);
  assert.equal(U.amount(pi), '1k · $0.12');
  assert.equal(U.describe(pi, t0 + 60000).text, '1k · $0.12 · 1m');
  assert.deepEqual(U.totalRows({...pi, cost: null}).at(-1), ['Cost', 'unknown model']);
});
