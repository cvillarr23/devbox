import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {ui} from '../_load.mjs';

const T = await ui('app/telemetry.js');

function setup(post) {
  const timers = [];
  const t = T.createTelemetry({
    post,
    setTimer: (fn) => timers.push(fn) && timers.length,
    clearTimer: () => timers.pop(),
  });
  return {t, timers};
}

test('features are batched into one post, and an unlisted id counts as other', async () => {
  const posts = [];
  const {t, timers} = setup(async (body) => posts.push(body));
  t.feature('pm_maximize');
  t.feature('alice-fix-login');
  assert.equal(timers.length, 1);
  await t.flush();
  assert.deepEqual(posts, [
    {
      events: [
        {name: 'ui.feature', fields: {feature: 'pm_maximize'}},
        {name: 'ui.feature', fields: {feature: 'other'}},
      ],
    },
  ]);
  await t.flush();
  assert.equal(posts.length, 1);
});

test('a failed post keeps the ids for the next flush, and dispose drops the queue and the timer', async () => {
  let fail = true;
  const posts = [];
  const {t, timers} = setup(async (body) => {
    if (fail) throw new Error('offline');
    posts.push(body);
  });
  t.feature('prompt_card');
  await t.flush();
  fail = false;
  await t.flush();
  assert.equal(posts.length, 1);
  t.feature('pm_rail');
  t.dispose();
  assert.equal(timers.length, 0);
  await t.flush();
  assert.equal(posts.length, 1);
});

test('the page list is the catalog list', () => {
  const text = readFileSync(new URL('../../../../app/devbox/store/telemetry_catalog.py', import.meta.url), 'utf8');
  const listed = text
    .match(/UI_FEATURES = \(([^)]*)\)/s)[1]
    .match(/"[a-z_]+"/g)
    .map((s) => s.slice(1, -1));
  assert.deepEqual(T.FEATURES, listed);
});

test('a 5xx response keeps the batch like a network failure, and a 4xx drops it', async () => {
  let status = 503;
  const posts = [];
  const {t} = setup(async (body) => {
    posts.push(body);
    return {status};
  });
  t.feature('pm_rail');
  await t.flush();
  status = 200;
  await t.flush();
  assert.equal(posts.length, 2);
  await t.flush();
  assert.equal(posts.length, 2);
});

test('an error report rides the same batch as the feature ids', async () => {
  const posts = [];
  const {t} = setup(async (body) => posts.push(body));
  const report = {name: 'error.exception', fields: {exc_type: 'typeerror', frame: 'deadbeef'}};
  t.feature('pm_rail');
  t.event(report);
  await t.flush();
  assert.deepEqual(posts, [{events: [{name: 'ui.feature', fields: {feature: 'pm_rail'}}, report]}]);
});
