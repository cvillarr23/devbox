import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const F = await ui('app/attention-feed-model.js');
const {createFeed} = await ui('app/attention-feed-core.js');

const node = (level) => ({attention: {level}});

test('the feed folds snapshots and patches into the needs-you count, and ignores an older patch', () => {
  let s = F.reduce(null, 'snapshot', {rev: 3, nodes: {a: node('needs'), b: node('check'), c: node('needs')}});
  assert.equal(F.count(s), 2);
  s = F.reduce(s, 'patch', {rev: 4, nodes: {a: null, b: node('needs')}});
  assert.equal(F.count(s), 2);
  assert.equal(F.reduce(s, 'patch', {rev: 2, nodes: {d: node('needs')}}), s);
  assert.equal(F.count(null), 0);
  assert.equal(F.countList([node('needs'), node('idle'), {}]), 1);
});

test('the title carries the count, and replaces an older one', () => {
  assert.equal(F.titleWith('devbox · graph', 3), '(3) devbox · graph');
  assert.equal(F.titleWith('(3) devbox · graph', 1), '(1) devbox · graph');
  assert.equal(F.titleWith('(3) devbox · graph', 0), 'devbox · graph');
});

test('a notification names the session and why, with one tag per session', () => {
  assert.deepEqual(
    F.notification({session: 'api-auth', level: 'needs', reason: 'pr_ready', ref: 'acme/web#231', pm: 'pm-web', at: 1}),
    {
      title: 'api-auth has a PR ready for review',
      body: 'Under pm-web · acme/web#231',
      tag: 'devbox-attention-api-auth',
      url: '/view/api-auth',
    },
  );
  assert.equal(F.notification({session: 'x', reason: 'plan', ref: '0-3'}).body, 'devbox', 'a prompt id is not shown');
  assert.equal(F.notification({session: 'x', reason: 'new_reason'}).title, 'x needs you');
});

test('the favicon gets a dot only while sessions need you', () => {
  assert.doesNotMatch(F.faviconSvg(0), /circle/);
  assert.match(F.faviconSvg(2), /circle/);
});

// A fake browser: EventSource instances to drive, a fetch for /api/sessions, and manual timers.
function fakeEnv(list = []) {
  const sources = [],
    timers = [];
  class EventSource {
    constructor(url) {
      this.url = url;
      this.on = {};
      this.readyState = 1;
      sources.push(this);
    }
    addEventListener(kind, fn) {
      this.on[kind] = fn;
    }
    emit(kind, data) {
      this.on[kind]({data: JSON.stringify(data)});
    }
    close() {
      this.readyState = 2;
    }
  }
  return {
    sources,
    timers,
    EventSource,
    fetch: async () => ({ok: true, json: async () => list}),
    setInterval: (fn) => {
      timers.push(fn);
      return timers.length;
    },
    clearInterval: () => {},
    setTimeout: (fn) => {
      timers.push(fn);
      return timers.length;
    },
    clearTimeout: () => {},
  };
}

test('the core reports count changes once each and passes attention events through', () => {
  const env = fakeEnv(),
    got = [];
  createFeed((m) => got.push(m), env);
  const es = env.sources[0];
  assert.equal(es.url, '/api/events');
  es.emit('snapshot', {rev: 1, nodes: {a: node('needs')}});
  es.emit('patch', {rev: 2, nodes: {b: node('idle')}});
  es.emit('attention', {session: 'a', level: 'needs', reason: 'plan'});
  assert.deepEqual(got, [{count: 1}, {event: {session: 'a', level: 'needs', reason: 'plan'}}]);
});

test('a refused stream falls back to polling /api/sessions for the count, and tries the stream again', async () => {
  const env = fakeEnv([node('needs'), node('needs')]),
    got = [];
  createFeed((m) => got.push(m), env);
  env.sources[0].readyState = 2;
  env.sources[0].onerror();
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(got, [{count: 2}]);
  assert.equal(env.timers.length, 2, 'a poll and a stream retry');
  env.timers[1]();
  assert.equal(env.sources.length, 2);
});
