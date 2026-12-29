// The /stats page itself, mounted on the fake DOM with a fake fetch: which request a choice sends, and
// what a late, missing or failed answer leaves on screen.
import {test, afterEach} from 'node:test';
import assert from 'node:assert/strict';
import {pathToFileURL} from 'node:url';
import {WEB, ui} from '../ui/_load.mjs';
import {installDom} from './_dom.mjs';

const {render} = await ui('index.js');

// Preact runs effects after a frame, which without requestAnimationFrame is a 35 ms timer that then arms a
// second one: a stalled event loop can let a longer sleep here end between the two. Make the frame an
// immediate, so that waiting follows the event loop's order and not the clock.
(await import('preact')).options.requestAnimationFrame = (flush) => setImmediate(flush);

/** Lets a click or an answer reach the screen: render, effects, then what those effects caused. */
async function settle() {
  for (let turn = 0; turn < 3; turn++) await new Promise((r) => setImmediate(r));
}

const summary = (sessions) => ({
  sessions: {
    total: sessions,
    by_role: {},
    by_agent: {},
    by_env_type: {},
    by_family_effort: {},
    lifetime_seconds: {p50: null, p90: null},
    prs_merged: 0,
  },
  cost: {usd: 0, by_family: {}, by_role: {}, by_family_role: {}, per_merged_pr: null, tokens: {}},
  reliability: {
    sessions,
    counts: {},
    per_100_sessions: {},
    by_version: {},
    tick: {count: 0, p50: null, p95: null, failures: 0},
  },
  skills: {},
  perf: {spawn: {}, terminal_switch: {}},
  usage: {ui: {}, cli: {}, mcp: {}},
  per_day: [],
});

let root,
  asked,
  pages = 0;

/** Mounts a fresh copy of the page; `asked` collects its /api/stats reads, each answered by hand. */
async function open(query = '') {
  root = installDom('http://devbox.test/stats' + query, 'stats');
  asked = [];
  globalThis.fetch = (url) =>
    new Promise((resolve, reject) => {
      if (String(url).startsWith('/api/stats?')) asked.push({url: String(url), resolve, reject});
    });
  await import(pathToFileURL(WEB + 'pages/stats/stats.js').href + '?' + ++pages);
  await settle();
}

afterEach(() => render(null, root));

async function answer(read, sessions, status = 200, body) {
  read.resolve({
    ok: status < 400,
    status,
    json: async () => body || {install: 'x', days: [], installs: ['laptop', 'server'], summary: summary(sessions)},
  });
  await settle();
}

async function choose(install) {
  const [select] = root.all((e) => e.localName === 'select');
  select.value = install;
  select.emit('change');
  await settle();
}

const button = (label) => root.all((e) => e.localName === 'button' && e.textContent.includes(label))[0];

test('choosing an install asks for it with ?install= and keeps it in the URL', async () => {
  await open();
  assert.equal(asked[0].url, '/api/stats?since=7&install=this');
  await answer(asked[0], 3);
  await choose('laptop');
  assert.equal(asked[1].url, '/api/stats?since=7&install=laptop');
  assert.equal(location.searchParams.get('install'), 'laptop');
});

test('an answer that arrives after a newer request is dropped', async () => {
  await open();
  await answer(asked[0], 3);
  await choose('laptop');
  await choose('server');
  await answer(asked[2], 222);
  await answer(asked[1], 111);
  assert.match(root.textContent, /222/);
  assert.doesNotMatch(root.textContent, /111/);
});

test('an unknown install offers the way back to this install', async () => {
  await open('?install=gone');
  await answer(asked[0], 0, 404, {error: 'no install named gone'});
  assert.match(root.textContent, /no install named gone/);
  button('Back to this install').emit('click');
  await settle();
  assert.equal(asked[1].url, '/api/stats?since=7&install=this');
});

test('a network failure keeps the old numbers, shows the error and retries', async () => {
  await open();
  await answer(asked[0], 333);
  await choose('laptop');
  asked[1].reject(new TypeError('Failed to fetch'));
  await settle();
  assert.match(root.textContent, /Could not load stats: Failed to fetch/);
  assert.match(root.textContent, /333/);
  button('Retry').emit('click');
  await settle();
  assert.equal(asked[2].url, '/api/stats?since=7&install=laptop');
});

test("the Reliability card says why things failed, and names devbox's own exceptions", async () => {
  await open();
  const s = summary(2);
  Object.assign(s.reliability, {
    stop_failures: {rate_limit: 2},
    exceptions: {hub: {keyerror: 4}},
    tool_failures: {by_tool: {mcp_devbox: 3}, by_cause: {exit_nonzero: 5}},
    tool_refusals: {by_tool: {webfetch: 2}},
  });
  await answer(asked[0], 2, 200, {install: 'this', days: [], installs: [], summary: s});
  for (const text of [
    'Stop failures by API error',
    'rate_limit',
    'Tool failures by tool',
    'mcp_devbox',
    'Tool failures by cause',
    'exit_nonzero',
    'Refused tool calls by tool',
    'webfetch',
    'devbox exceptions by source and type',
    'hub · keyerror',
  ])
    assert.ok(root.textContent.includes(text), text);
});
