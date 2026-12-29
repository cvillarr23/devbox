import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const T = await ui('app/error-reports.js');
const v8 = (...frames) => ['Error: boom with /home/me/secret and me@example.com', ...frames].join('\n');
const own = '    at loadSessions (http://h:7680/static/abc/pages/home.js:10:5)';

test('only a type and a hash of our own function name are reported', async () => {
  const event = await T.errorEvent({name: 'TypeError', message: 'token abc', stack: v8(own)});
  assert.deepEqual(Object.keys(event.fields).sort(), ['exc_type', 'frame']);
  assert.equal(event.fields.exc_type, 'typeerror');
  assert.match(event.fields.frame, /^[0-9a-f]{8}$/);
  assert.doesNotMatch(JSON.stringify(event), /secret|example|boom|abc/);
});

test('a vendor frame is reported as external, the same for every vendor function', async () => {
  const a = await T.errorEvent({name: 'Error', stack: v8('    at f (http://h/static/abc/vendor/preact/x.js:1:1)')});
  const b = await T.errorEvent({name: 'Error', stack: v8('    at g (http://h/static/abc/vendor/y.js:1:1)')});
  assert.equal(a.fields.frame, b.fields.frame);
});

test('an error from a data: or blob: URL is dropped', async () => {
  assert.equal(await T.errorEvent({name: 'Error', stack: v8('    at x (data:text/javascript,boom:1:1)')}), null);
  assert.equal(await T.errorEvent({name: 'Error', stack: v8('    at x (blob:http://h/uuid:1:1)')}), null);
});

test('an unknown error class is other, and the reporter stops after its page cap', async () => {
  assert.equal(T.excType({name: 'AbortError'}), 'other');
  const listeners = {};
  const win = {
    addEventListener: (k, f) => {
      listeners[k] = f;
    },
    removeEventListener() {},
  };
  const posts = [];
  T.installErrorReporter(win, (event) => posts.push(event));
  for (let i = 0; i < 30; i++) await listeners.error({error: {name: 'Error', stack: v8(own)}});
  assert.equal(posts.length, 20);
});
