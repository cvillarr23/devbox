import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const {pollScheduler} = await ui('base/use-poll.js');

// A fake clock and visibility: timers run only when flush() is called.
function fakeEnv() {
  const timers = new Map();
  let id = 0,
    visible = true,
    onVis = null;
  return {
    timers,
    setTimeout(f) {
      timers.set(++id, f);
      return id;
    },
    clearTimeout(t) {
      timers.delete(t);
    },
    visible: () => visible,
    onVisibility(cb) {
      onVis = cb;
      return () => {
        onVis = null;
      };
    },
    async flush() {
      const fs = [...timers.values()];
      timers.clear();
      for (const f of fs) await f();
    },
    setVisible(v) {
      visible = v;
      if (onVis) onVis();
    },
    get subscribed() {
      return onVis !== null;
    },
  };
}

const settle = () => new Promise((r) => setImmediate(r));

test('runs at once, then once per interval', async () => {
  const env = fakeEnv();
  let n = 0;
  pollScheduler(
    () => {
      n++;
    },
    1000,
    env,
  );
  await settle();
  assert.equal(n, 1);
  await env.flush();
  await env.flush();
  assert.equal(n, 3);
});

test('a hidden tab stops polling and becoming visible refreshes at once', async () => {
  const env = fakeEnv();
  let n = 0;
  pollScheduler(
    () => {
      n++;
    },
    1000,
    env,
  );
  await settle();
  env.setVisible(false);
  assert.equal(env.timers.size, 0);
  await env.flush();
  assert.equal(n, 1);
  env.setVisible(true);
  await settle();
  assert.equal(n, 2);
});

test('coming back online polls at once instead of waiting for the pending timer', async () => {
  const env = fakeEnv();
  let n = 0;
  pollScheduler(
    () => {
      n++;
    },
    1000,
    env,
  );
  await settle();
  assert.equal(env.timers.size, 1);
  env.setVisible(true);
  await settle();
  assert.equal(n, 2);
  assert.equal(env.timers.size, 1);
});

test('stop leaves no timer and no listener', async () => {
  const env = fakeEnv();
  const s = pollScheduler(() => {}, 1000, env);
  await settle();
  assert.equal(s.pending, true);
  s.stop();
  assert.equal(env.timers.size, 0);
  assert.equal(env.subscribed, false);
});

test('a failing poll keeps polling', async () => {
  const env = fakeEnv();
  let n = 0;
  const err = console.error;
  console.error = () => {};
  try {
    pollScheduler(
      () => {
        n++;
        throw new Error('502');
      },
      1000,
      env,
    );
    await settle();
    await env.flush();
  } finally {
    console.error = err;
  }
  assert.equal(n, 2);
  assert.equal(env.timers.size, 1);
});

test('becoming visible during a run polls again right after it, not a full interval later', async () => {
  const env = fakeEnv();
  let n = 0,
    release;
  pollScheduler(
    () => {
      n++;
      return new Promise((r) => {
        release = r;
      });
    },
    1000,
    env,
  );
  await settle();
  env.setVisible(false);
  env.setVisible(true);
  assert.equal(n, 1);
  const first = release;
  first();
  await settle();
  assert.equal(n, 2);
  release();
  await settle();
  assert.equal(env.timers.size, 1);
});
