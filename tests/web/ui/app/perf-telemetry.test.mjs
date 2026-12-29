import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {ui} from '../_load.mjs';

const P = await ui('app/perf-telemetry.js');
const T = await ui('app/telemetry.js');

const clock = () => {
  let t = 0;
  const now = () => t;
  now.advance = (ms) => {
    t += ms;
  };
  return now;
};
const queue = () => {
  const posts = [],
    timers = [];
  const telemetry = T.createTelemetry({
    post: async (body) => {
      posts.push(body);
      return {status: 200};
    },
    setTimer: (fn) => timers.push(fn) && 1,
    clearTimer() {},
  });
  return {telemetry, posts, flush: () => telemetry.flush()};
};

test('the page env-type list is the catalog list', () => {
  const text = readFileSync(new URL('../../../../app/devbox/store/telemetry_catalog.py', import.meta.url), 'utf8');
  const listed = text
    .match(/^ENV_TYPES = \(([^)]*)\)/m)[1]
    .match(/"[a-z]+"/g)
    .map((s) => s.slice(1, -1));
  assert.deepEqual(P.ENV_TYPES, listed);
});

test('a switch is timed from the click to the first frame, in seconds', async () => {
  const now = clock(),
    q = queue();
  const timer = P.createSwitchTimer({telemetry: q.telemetry, now});
  timer.start('a');
  now.advance(250);
  timer.finish('a', 'ssh');
  timer.finish('a', 'ssh'); // a second frame of the same terminal is not another switch
  await q.flush();
  assert.deepEqual(q.posts, [
    {events: [{name: 'perf.terminal_switch_seconds', fields: {env_type: 'ssh'}, value: 0.25}]},
  ]);
});

test('a newer switch or a cancel drops the one in flight, and a stray frame reports nothing', async () => {
  const now = clock(),
    q = queue();
  const timer = P.createSwitchTimer({telemetry: q.telemetry, now});
  timer.start('a');
  now.advance(100);
  timer.start('b');
  now.advance(40);
  timer.finish('a', 'local'); // the abandoned switch's frame arrives late
  assert.equal(timer.active, 'b');
  timer.cancel(); // navigated away
  timer.finish('b', 'local');
  await q.flush();
  assert.deepEqual(q.posts, []);
});

test('only a number and a catalog env-type name are sent', async () => {
  const now = clock(),
    q = queue();
  const timer = P.createSwitchTimer({telemetry: q.telemetry, now});
  timer.start('a');
  now.advance(1000);
  timer.finish('a', 'my-private-host');
  await q.flush();
  assert.deepEqual(q.posts, [
    {events: [{name: 'perf.terminal_switch_seconds', fields: {env_type: 'unknown'}, value: 1}]},
  ]);
});

test('perf events share the feature queue and its one post', async () => {
  const q = queue();
  q.telemetry.feature('pm_rail');
  q.telemetry.event({name: 'perf.ws_reconnect', fields: {env_type: 'local', side: 'tree_stream'}});
  await q.flush();
  assert.equal(q.posts.length, 1);
  assert.deepEqual(
    q.posts[0].events.map((e) => e.name),
    ['ui.feature', 'perf.ws_reconnect'],
  );
});

test('the tree stream counts an open that follows an error, not the first open', async () => {
  const q = queue(),
    handlers = {};
  const stream = {
    addEventListener: (type, fn) => {
      handlers[type] = fn;
    },
  };
  P.watchReconnects(stream, () => 'kubernetes', q.telemetry);
  handlers.open();
  handlers.error();
  handlers.error();
  handlers.open();
  handlers.open();
  await q.flush();
  assert.deepEqual(q.posts, [
    {events: [{name: 'perf.ws_reconnect', fields: {env_type: 'kubernetes', side: 'tree_stream'}}]},
  ]);
});
