import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {ui} from '../_load.mjs';

const {createUploads, badgeText, stateText, sizeText, toBase64, MAX_BYTES, CHUNK} =
  await ui('widgets/files/files-model.js');

const file = (name, bytes) => Object.assign(new Blob([bytes]), {name});
const pattern = (n) => Uint8Array.from({length: n}, (_, i) => i % 251);
const ok = (data) => ({ok: true, status: 200, data});

// A server that keeps what arrives, as uploads.write_chunk does. FAIL(call) may answer in its place.
function fakeServer(fail = () => undefined) {
  const parts = new Map(),
    saved = [],
    calls = [];
  const api = async (path, {method, body}) => {
    const call = {path, method, body};
    calls.push(call);
    const failed = await fail(call, calls.length);
    if (failed) return failed;
    if (path !== '/uploads') return ok({});
    const part = parts.get(body.id) || Buffer.alloc(0);
    const next = body.offset === part.length ? Buffer.concat([part, Buffer.from(body.data, 'base64')]) : part;
    parts.set(body.id, next);
    if (next.length < body.size) return ok({received: next.length});
    saved.push({name: body.name, bytes: next});
    return ok({received: next.length, name: body.name, path: '/w/.devbox-uploads/one/' + body.name});
  };
  return {api, saved, calls};
}

function setup(fail) {
  const server = fakeServer(fail);
  const seen = {items: []};
  const uploads = createUploads({
    api: server.api,
    onChange: (items) => {
      seen.items = items;
    },
  });
  return {server, seen, uploads};
}

test('a file arrives whole, a bounded chunk at a time', async () => {
  const {server, seen, uploads} = setup();
  const bytes = pattern(CHUNK * 2 + 77);
  await uploads.add([file('a.png', bytes)]);
  assert.deepEqual(server.saved[0].bytes, Buffer.from(bytes));
  assert.deepEqual(
    server.calls.map((c) => c.body.offset),
    [0, CHUNK, CHUNK * 2],
  );
  assert.deepEqual([seen.items[0].state, seen.items[0].path], ['done', '/w/.devbox-uploads/one/a.png']);
});

test('an empty file is one request', async () => {
  const {server, seen, uploads} = setup();
  await uploads.add([file('empty', new Uint8Array())]);
  assert.equal(server.calls.length, 1);
  assert.equal(seen.items[0].state, 'done');
});

test('files go one after another, and one that fails does not stop the next', async () => {
  const {server, seen, uploads} = setup(
    ({body}) => body.name === 'a' && {ok: false, status: 400, data: {error: 'no such folder'}},
  );
  await uploads.add([file('a', pattern(3)), file('b', pattern(3))]);
  assert.deepEqual(
    seen.items.map((i) => i.state),
    ['failed', 'done'],
  );
  assert.equal(stateText(seen.items[0]), 'Upload failed: no such folder');
  assert.deepEqual(
    server.saved.map((s) => s.name),
    ['b'],
  );
});

test('a network failure keeps the row, and Retry goes on where it stopped', async () => {
  let down = true;
  const {server, seen, uploads} = setup(({body}) => {
    if (down && body.offset === CHUNK) throw new TypeError('Failed to fetch');
  });
  await uploads.add([file('a', pattern(CHUNK + 5))]);
  assert.deepEqual(
    [seen.items[0].state, seen.items[0].error, seen.items[0].sent],
    ['failed', 'could not reach devbox', CHUNK],
  );
  down = false;
  await uploads.retry(seen.items[0].key);
  assert.equal(seen.items[0].state, 'done');
  assert.deepEqual(
    server.calls.map((c) => c.body.offset),
    [0, CHUNK, CHUNK],
  );
  assert.deepEqual(server.saved[0].bytes, Buffer.from(pattern(CHUNK + 5)));
});

test('Retry after the server refused begins again under a new id', async () => {
  let refuse = true;
  const {server, uploads, seen} = setup(
    ({body}) => refuse && body.offset === CHUNK && {ok: false, status: 400, data: {error: 'gone'}},
  );
  await uploads.add([file('a', pattern(CHUNK + 5))]);
  refuse = false;
  await uploads.retry(seen.items[0].key);
  assert.deepEqual(
    server.calls.map((c) => c.body.offset),
    [0, CHUNK, 0, CHUNK],
  );
  assert.notEqual(server.calls[0].body.id, server.calls[2].body.id);
});

test('a server that takes nothing in fails the upload instead of looping', async () => {
  const {seen, server, uploads} = setup(() => ok({received: 0}));
  await uploads.add([file('a', pattern(5))]);
  assert.equal(seen.items[0].state, 'failed');
  assert.equal(server.calls.length, 3);
});

test('a file over the limit is refused without a request', async () => {
  const {server, seen, uploads} = setup();
  await uploads.add([{name: 'big', size: MAX_BYTES + 1}]);
  assert.deepEqual([seen.items[0].state, seen.items[0].tooLarge], ['failed', true]);
  assert.equal(server.calls.length, 0);
});

test('cancelling stops after the chunk in flight, drops the server part and goes on with the next', async () => {
  const {server, seen, uploads} = setup(({body}) => {
    if (body && body.name === 'a') uploads.remove(1);
  });
  await uploads.add([file('a', pattern(CHUNK * 3)), file('b', pattern(3))]);
  assert.deepEqual(
    server.calls.map((c) => [c.method, c.path]),
    [
      ['POST', '/uploads'],
      ['DELETE', '/uploads/' + server.calls[0].body.id],
      ['POST', '/uploads'],
    ],
  );
  assert.deepEqual(
    seen.items.map((i) => [i.name, i.state]),
    [['b', 'done']],
  );
});

test('a file that completed despite the cancel is shown as uploaded', async () => {
  const {seen, uploads} = setup(() => {
    uploads.remove(1);
  });
  await uploads.add([file('a', pattern(3))]);
  assert.equal(seen.items[0].state, 'done');
});

test('stopping ends the upload and publishes nothing more', async () => {
  const {server, uploads} = setup(() => {
    uploads.stop();
  });
  await uploads.add([file('a', pattern(CHUNK * 3)), file('b', pattern(3))]);
  assert.deepEqual(
    server.calls.map((c) => c.method),
    ['POST', 'DELETE'],
  );
});

test('a finished file is passed on once, and only when asked', async () => {
  const {server, seen, uploads} = setup();
  await uploads.add([file('a.log', pattern(3))]);
  assert.equal(server.calls.length, 1);
  await uploads.share(1, 'message');
  await uploads.share(1, 'message');
  await uploads.share(1, 'notes');
  const [, message, notes] = server.calls;
  assert.equal(server.calls.length, 3);
  assert.deepEqual([message.path, message.body.to, message.body.kind], ['/messages', 'pm', 'update']);
  assert.match(message.body.body, /\/w\/\.devbox-uploads\/one\/a\.log/);
  assert.deepEqual([notes.path, notes.method, notes.body.ops[0].op], ['/widgets/notes', 'PATCH', 'append']);
  assert.deepEqual(seen.items[0].shares, {message: 'done', notes: 'done'});
});

test('a message that failed says so and can be sent again', async () => {
  let down = true;
  const {seen, uploads} = setup(
    ({path}) => down && path === '/messages' && {ok: false, status: 503, data: {error: 'target offline'}},
  );
  await uploads.add([file('a', pattern(3))]);
  await uploads.share(1, 'message');
  assert.equal(seen.items[0].shareError, 'Could not message the agent: target offline');
  down = false;
  await uploads.share(1, 'message');
  assert.deepEqual([seen.items[0].shares.message, seen.items[0].shareError], ['done', null]);
});

test('the badge counts what is under way, then what failed', () => {
  const items = (...states) => states.map((state) => ({state}));
  assert.equal(badgeText(items('uploading', 'queued', 'failed', 'done')), '2 uploading');
  assert.equal(badgeText(items('failed', 'done')), '1 failed');
  assert.equal(badgeText(items('done')), null);
});

test('sizes and base64', () => {
  assert.deepEqual([12, 48200, MAX_BYTES, 3.4 * 1024 * 1024].map(sizeText), ['12 B', '47 KiB', '25 MiB', '3.4 MiB']);
  assert.equal(toBase64(pattern(20000)), Buffer.from(pattern(20000)).toString('base64'));
});

test('the page and the server have the same limit', () => {
  const python = readFileSync(new URL('../../../../app/devbox/runtime/uploads.py', import.meta.url), 'utf8');
  assert.equal(python.match(/^MAX_BYTES = (.*)$/m)[1], `${MAX_BYTES / 1024 / 1024} * 1024 * 1024`);
});
