// The /stats page's numbers from /api/stats, formatted like `devbox stats`.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const M = await ui('session/stats-model.js');

const SUMMARY = {
  sessions: {total: 4, by_role: {pm: 1, worker: 3}, by_agent: {claude: 3, codex: 1}, by_env_type: {local: 4},
    lifetime_seconds: {p50: 5400, p90: null}, prs_merged: 2},
  cost: {usd: 12.5, by_family: {'sonnet-5': 0.5, 'opus-5-5': 12.0}, by_role: {pm: 4.0, worker: 8.5}, per_merged_pr: 6.25,
    tokens: {'opus-5-5': {input: 1200, output: 3_400_000, read: 0, write: 0}}},
  reliability: {sessions: 4, counts: {stuck: 1, tool_failures: 6}, per_100_sessions: {stuck: 25.0, tool_failures: 150.0, stalled: null},
    tick: {count: 100, p50: 0.014, p95: 0.041, failures: 0}},
  per_day: [{day: '2026-12-23', sessions: 0, cost_usd: 0}, {day: '2026-12-24', sessions: 4, prs_merged: 2, cost_usd: 12.5}],
};

test('ranges map to ?since= days, and an unknown one falls back to a week', () => {
  assert.deepEqual(M.RANGES.map(M.sinceOf), [7, 30, 90]);
  assert.equal(M.sinceOf('1y'), 7);
});

test('numbers read like devbox stats', () => {
  assert.deepEqual([M.usd(null), M.usd(0), M.usd(0.004), M.usd(6.25), M.usd(1234.5)], ['–', '$0.00', '<$0.01', '$6.25', '$1,235']);
  assert.deepEqual([M.tokens(999), M.tokens(1200), M.tokens(3_400_000), M.tokens(2e9)], ['999', '1.2k', '3.4M', '2.0G']);
  assert.deepEqual([null, 42, 300, 5400, 7200, 146_880, 200_000].map(M.duration), ['–', '42s', '5m', '1h30m', '2h', '40h48m', '2d7h']);
  assert.deepEqual([M.ms(0.0141), M.ms(null)], ['14 ms', '–']);
  assert.equal(M.dayLabel('2026-12-04'), 'Dec 4');
});

test('the headline tiles carry the totals and their split, largest first', () => {
  const [sessions, cost, merged, per, life] = M.headline(SUMMARY);
  assert.deepEqual(sessions, {label: 'Sessions ended', value: '4', hint: 'worker 3 · pm 1'});
  assert.deepEqual([cost.value, cost.hint], ['$12.50', 'worker $8.50 · pm $4.00']);
  assert.deepEqual([merged.value, per.value], ['2', '$6.25']);
  assert.deepEqual([life.value, life.hint], ['1h30m', 'median · p90 –']);
});

test('model families sort by cost and carry their tokens', () => {
  const [opus, sonnet] = M.families(SUMMARY.cost);
  assert.deepEqual([opus.label, opus.display, opus.hint], ['opus-5-5', '$12.00', '1.2k in · 3.4M out · 0 cache read · 0 cache write']);
  assert.deepEqual([sonnet.label, sonnet.hint], ['sonnet-5', '']);
});

test('reliability lists every kind in a fixed order, with its rate and count', () => {
  const rows = M.reliability(SUMMARY.reliability);
  assert.equal(rows.length, M.RELIABILITY.length);
  const by = Object.fromEntries(rows.map((r) => [r.label, r]));
  assert.deepEqual([by.Stuck.value, by.Stuck.display], [25, '25.0 (1)']);
  assert.deepEqual([by['Tool failures'].display, by.Stalled.display, by.Stalled.value], ['150.0 (6)', '– (0)', 0]);
  assert.deepEqual(M.tick(SUMMARY.reliability).map((t) => t.value), ['14 ms', '41 ms', '0']);
});

test('days are columns oldest first, and a range with nothing in it is empty', () => {
  assert.deepEqual(M.days(SUMMARY.per_day, 'cost_usd', M.usd).map((d) => [d.label, d.value, d.display]), [['Dec 23', 0, '$0.00'], ['Dec 24', 12.5, '$12.50']]);
  assert.deepEqual(M.days(SUMMARY.per_day, 'prs_merged').map((d) => d.value), [0, 2]);
  assert.equal(M.isEmpty(SUMMARY), false);
  assert.equal(M.isEmpty({...SUMMARY, sessions: {...SUMMARY.sessions, total: 0}, cost: {...SUMMARY.cost, usd: 0}}), true);
  assert.equal(M.isEmpty(null), true);
});
