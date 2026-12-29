import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const {gatewayCalls} = await ui('session/gateway-calls.js');

async function withFetch(reply, run) {
  const sent = [];
  const saved = globalThis.fetch;
  globalThis.fetch = async (url, options) => {
    sent.push([url, options]);
    return typeof reply === 'function' ? reply() : reply;
  };
  try {
    return [await run(), sent];
  } finally {
    globalThis.fetch = saved;
  }
}

const ok = (data = {}) => ({ok: true, status: 200, json: async () => data});
const json = (options) => JSON.parse(options.body);
const s = {name: 'api/auth v2', uid: 'u1'};

test('createSession posts the request path and body', async () => {
  const request = {path: '/api/spawn', body: {name: 'a', agent: 'claude'}};
  const [, sent] = await withFetch(ok({name: 'a'}), () => gatewayCalls.createSession(request));
  assert.equal(sent[0][0], '/api/spawn');
  assert.equal(sent[0][1].method, 'POST');
  assert.deepEqual(json(sent[0][1]), request.body);
});

test('listSessions reads the session list', async () => {
  const [, sent] = await withFetch(ok([]), () => gatewayCalls.listSessions());
  assert.equal(sent[0][0], '/api/sessions');
  assert.equal(sent[0][1], undefined);
});

test('session calls encode the name and send the body', async () => {
  const base = '/api/sessions/api%2Fauth%20v2';
  const cases = [
    ['openNeeds', () => gatewayCalls.openNeeds(s), 'GET', base + '/widgets/needs', undefined],
    [
      'attention',
      () => gatewayCalls.attention(s, {action: 'dismiss'}),
      'POST',
      base + '/attention',
      {action: 'dismiss'},
    ],
    [
      'message',
      () => gatewayCalls.message(s, {to: 'pm', body: 'hi'}),
      'POST',
      base + '/messages',
      {to: 'pm', body: 'hi'},
    ],
    ['input', () => gatewayCalls.input(s, {text: 'hi'}), 'POST', base + '/input', {text: 'hi'}],
    ['reconnect', () => gatewayCalls.reconnect(s, {force: true}), 'POST', base + '/reconnect', {force: true}],
    ['kill', () => gatewayCalls.kill(s), 'DELETE', base, undefined],
  ];
  for (const [, run, method, path, body] of cases) {
    const [, sent] = await withFetch(ok({}), run);
    assert.equal(sent[0][0], path);
    assert.equal(sent[0][1] && sent[0][1].method, method === 'GET' ? undefined : method);
    assert.deepEqual(body === undefined ? undefined : json(sent[0][1]), body);
  }
});

test('saveSetting sends the settings request as built', async () => {
  const request = {
    path: '/api/sessions/a/meta',
    options: {method: 'PATCH', headers: {'Content-Type': 'application/json'}, body: '{"auto_nudge":true}'},
  };
  const [, sent] = await withFetch(ok({}), () => gatewayCalls.saveSetting(s, request));
  assert.equal(sent[0][0], request.path);
  assert.deepEqual(sent[0][1], request.options);
});

test('fetchJson returns the parsed body and preserves the error status', async () => {
  let [data, sent] = await withFetch(ok({providers: []}), () => gatewayCalls.fetchJson('/api/providers?keys=0'));
  assert.deepEqual(data, {providers: []});
  assert.equal(sent[0][0], '/api/providers?keys=0');

  const stale = () => ({ok: false, status: 409, json: async () => ({error: 'stale base_rev'})});
  await assert.rejects(
    withFetch(stale, () => gatewayCalls.fetchJson('/api/sessions')),
    (e) => {
      assert.equal(e.message, 'stale base_rev');
      assert.equal(e.status, 409);
      return true;
    },
  );
  const bare = () => ({ok: false, status: 500, json: async () => {}});
  await assert.rejects(
    withFetch(bare, () => gatewayCalls.fetchJson('/api/sessions')),
    {
      message: 'Request failed (500)',
      status: 500,
    },
  );
});

test('a network failure is not replaced with a status error', async () => {
  const saved = globalThis.fetch;
  globalThis.fetch = async () => {
    throw new TypeError('offline');
  };
  try {
    await assert.rejects(gatewayCalls.listSessions(), (e) => {
      assert.equal(e.message, 'offline');
      assert.equal(e.status, undefined);
      return true;
    });
  } finally {
    globalThis.fetch = saved;
  }
});
