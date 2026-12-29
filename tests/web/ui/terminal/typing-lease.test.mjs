import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {ui, WEB} from '../_load.mjs';

const {create} = await ui('terminal/typing-lease.js');
const {typingLease, TYPING_RENEW, TYPING_IDLE} = await ui('terminal/typing-lease-model.js');

const setup = () => {
  const calls = [];
  const fetch = async (url, init) => {
    calls.push({url, body: JSON.parse(init.body)});
    return {ok: true};
  };
  const leases = create({holder: 'tab-1', via: 'pm', fetch});
  return {calls, leases};
};

test('a page with its own transport sends no request, and a failed take is dropped', async () => {
  const sent = [];
  const send = async (session, action) => {
    sent.push([session, action]);
    return action !== 'take';
  };
  const fetch = () => assert.fail('it must not use HTTP');
  const leases = create({holder: 'tab-1', fetch, send});
  await leases.event('pm', 'key');
  await leases.event('pm', 'tick');
  assert.equal(leases.holding('pm'), false);
  assert.deepEqual(sent, [
    ['pm', 'take'],
    ['pm', 'release'],
  ]);
});

test('a key takes the lease on that session and a blur drops it', async () => {
  const {calls, leases} = setup();
  await leases.event('pm', 'key');
  assert.equal(leases.holding('pm'), true);
  await leases.event('pm', 'blur');
  assert.equal(leases.holding('pm'), false);
  assert.deepEqual(
    calls.map((c) => c.url),
    ['/api/sessions/pm/typing', '/api/sessions/pm/typing/release'],
  );
  assert.deepEqual(calls[0].body, {holder: 'tab-1', via: 'pm'});
});

test('one holder serves several sessions, each with its own lease', async () => {
  const {calls, leases} = setup();
  await leases.event('pm', 'key');
  await leases.event('child', 'key');
  await leases.event('pm', 'blur');
  assert.equal(leases.holding('child'), true);
  leases.releaseAll();
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(
    calls.map((c) => c.url.replace('/api/sessions/', '')),
    ['pm/typing', 'child/typing', 'pm/typing/release', 'child/typing/release', 'child/typing/release'],
    'released at once, and again behind any pending take',
  );
  assert.equal(leases.holding('child'), false);
  await leases.event('child', 'key');
  assert.equal(
    calls.at(-1).url,
    '/api/sessions/child/typing',
    'a restored page takes the lease again on its first key',
  );
});

test('the lease reports when it starts and stops being held', async () => {
  const {leases} = setup();
  const seen = [];
  leases.onChange = (s) => seen.push(s + ':' + leases.holding(s));
  await leases.event('pm', 'key');
  await leases.event('pm', 'key');
  await leases.event('pm', 'blur');
  assert.deepEqual(seen, ['pm:true', 'pm:false']);
});

test('a failed take is released again', async () => {
  const calls = [];
  const leases = create({
    holder: 'h',
    fetch: async (url) => {
      calls.push(url);
      return {ok: false};
    },
  });
  await leases.event('pm', 'key');
  await new Promise((r) => setImmediate(r));
  assert.equal(leases.holding('pm'), false);
  assert.equal(calls.at(-1), '/api/sessions/pm/typing/release');
});

test('the full session page wires its own terminal to the lease', () => {
  const html = fs.readFileSync(WEB + 'pages/view.js', 'utf8');
  assert.match(html, /from '\.\.\/ui\/terminal\/typing-lease\.js'/);
  assert.match(html, /leases\.watchFrame\(NAME, term\)/);
  assert.match(html, /pagehide.*leases\.releaseAll/);
  assert.match(html, /term,\s+leases,/); // the PM workspace shares the same holder
  assert.match(html, /via: NAME/); // the take is audited on the PM's log too
});

test('the typing lease: a key takes it, keys renew it at most every 5 s, 10 s idle or a blur drop it', () => {
  const L = typingLease;
  let r = L(undefined, 'tick', 0);
  assert.deepEqual([r.send, r.wakeAt], [null, null]); // focus or a tick alone never takes it
  r = L(undefined, 'key', 1000);
  assert.deepEqual([r.send, r.wakeAt], ['take', 11000]);
  r = L(r.state, 'key', 3000);
  assert.deepEqual([r.send, r.wakeAt], [null, 13000]); // within the renew window: no request
  r = L(r.state, 'key', 6000);
  assert.deepEqual([r.send, r.wakeAt], ['take', 16000]); // 5 s since the last send: renewed
  r = L(r.state, 'tick', 15999);
  assert.deepEqual([r.send, r.wakeAt], [null, 16000]);
  r = L(r.state, 'tick', 16000);
  assert.deepEqual([r.send, r.wakeAt, r.state.holding], ['release', null, false]);
  r = L(r.state, 'tick', 17000);
  assert.equal(r.send, null); // released once
  r = L(r.state, 'key', 20000);
  assert.equal(r.send, 'take'); // the next key takes it again at once
  const blur = L(r.state, 'blur', 21000);
  assert.deepEqual([blur.send, blur.state.holding], ['release', false]);
  assert.equal(L(blur.state, 'blur', 22000).send, null);
  const failed = L(r.state, 'failed', 20100);
  assert.deepEqual([failed.send, failed.state.holding], ['release', false]); // it may have landed anyway
  assert.equal(L(failed.state, 'key', 20200).send, 'take'); // a failed take is retried on the next key
  assert.ok(TYPING_RENEW + TYPING_IDLE <= 15000); // the server's lease (TYPING_LEASE) outlives an idle renewal
});
