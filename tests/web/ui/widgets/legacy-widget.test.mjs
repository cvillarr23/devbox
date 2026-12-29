import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const {mountLegacy} = await ui('widgets/legacy-widget.js');

const el = {textContent: ''};
const ctx = {session: 'ui-1'};

test('mount runs with the element and ctx, and a returned function runs on teardown', () => {
  const calls = [];
  const teardown = mountLegacy(
    {
      mount(e, c) {
        calls.push(['mount', e, c]);
        return () => calls.push(['dispose']);
      },
    },
    el,
    ctx,
    assert.fail,
  );
  assert.deepEqual(calls, [['mount', el, ctx]]);
  teardown();
  assert.deepEqual(calls.at(-1), ['dispose']);
});

test('widget.unmount runs on teardown', () => {
  let unmounted = null;
  mountLegacy(
    {
      mount() {},
      unmount(e) {
        unmounted = e;
      },
    },
    el,
    ctx,
    assert.fail,
  )();
  assert.equal(unmounted, el);
});

test('a throwing mount reports the error and teardown still works', () => {
  let error = null;
  const teardown = mountLegacy(
    {
      mount() {
        throw new Error('nope');
      },
    },
    el,
    ctx,
    (e) => {
      error = e;
    },
  );
  assert.equal(error.message, 'nope');
  teardown();
});

test('an async mount reports a rejection, and its returned dispose runs on teardown', async () => {
  let error = null,
    disposed = false;
  mountLegacy(
    {
      mount: async () => {
        throw new Error('async nope');
      },
    },
    el,
    ctx,
    (e) => {
      error = e;
    },
  );
  const teardown = mountLegacy(
    {
      mount: async () => () => {
        disposed = true;
      },
    },
    el,
    ctx,
    assert.fail,
  );
  await new Promise((r) => setImmediate(r));
  assert.equal(error.message, 'async nope');
  teardown();
  assert.equal(disposed, true);
});
