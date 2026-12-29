import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const {createTerminalViewer} = await ui('terminal/terminal-viewer.js');

const flush = () => new Promise((resolve) => setImmediate(resolve));

function target() {
  const handlers = {};
  return {
    addEventListener: (type, fn) => {
      (handlers[type] ||= []).push(fn);
    },
    removeEventListener: (type, fn) => {
      handlers[type] = (handlers[type] || []).filter((f) => f !== fn);
    },
    emit: (type) => (handlers[type] || []).forEach((fn) => fn()),
    count: () => Object.values(handlers).flat().length,
  };
}

/** A page with one part holding `terminals`; it loads a terminal whenever it may, like the real ones. */
async function page({
  features = ['terminal-viewers'],
  terminals = {api: true},
  hidden = false,
  status = 200,
  ...options
} = {}) {
  const doc = {...target(), visibilityState: hidden ? 'hidden' : 'visible'};
  const win = {...target(), location: {protocol: 'https:', host: 'devbox.test'}};
  const t = {
    doc,
    win,
    sockets: [],
    loads: [],
    drops: [],
    loaded: new Set(),
    time: 0,
    timers: new Map(),
    features,
    status,
  };
  let timerId = 0;
  class Socket {
    constructor(url) {
      Object.assign(this, {url, readyState: 0, sent: []});
      t.sockets.push(this);
    }
    send(text) {
      this.sent.push(JSON.parse(text).terminals);
    }
    close() {
      this.readyState = 3;
    }
    open() {
      this.readyState = 1;
      this.onopen();
    }
    say(states, closed = []) {
      this.onmessage({data: JSON.stringify({terminals: states, closed})});
    }
    lose() {
      this.readyState = 3;
      this.onclose();
    }
  }
  t.viewer = createTerminalViewer({
    doc,
    win,
    id: 'viewer-1',
    Socket,
    now: () => t.time,
    fetch: async () => ({ok: t.status === 200, status: t.status, json: async () => ({features: t.features})}),
    setTimer: (fn, ms) => {
      t.timers.set(++timerId, {fn, at: t.time + ms});
      return timerId;
    },
    clearTimer: (id) => t.timers.delete(id),
    ...options,
  });
  const load = () => {
    for (const name of Object.keys(terminals)) {
      if (t.loaded.has(name) || !t.part.mayAttach(name)) continue;
      t.loaded.add(name);
      t.loads.push(name);
    }
  };
  t.part = t.viewer.register({
    drop: (name) => {
      t.loaded.delete(name);
      t.drops.push(name);
    },
    changed: load,
  });
  t.set = (next) => {
    terminals = next;
    t.part.set(next);
    load();
  };
  t.set(terminals);
  t.show = (state) => {
    doc.visibilityState = state;
    doc.emit('visibilitychange');
  };
  t.pass = async (ms) => {
    const end = t.time + ms;
    for (;;) {
      const due = [...t.timers].filter(([, timer]) => timer.at <= end).sort((a, b) => a[1].at - b[1].at)[0];
      if (!due) break;
      t.timers.delete(due[0]);
      t.time = due[1].at;
      due[1].fn();
      await flush();
    }
    t.time = end;
  };
  t.socket = () => t.sockets.at(-1);
  await flush();
  return t;
}

async function linked(options) {
  const t = await page(options);
  t.socket().open();
  t.socket().say(
    Object.fromEntries(Object.keys((options && options.terminals) || {api: true}).map((name) => [name, 'free'])),
  );
  return t;
}

test('hiding and showing the only viewer reconnects nothing, however long it was hidden', async () => {
  const t = await linked();
  t.show('hidden');
  await t.pass(3600e3);
  t.show('visible');
  assert.deepEqual(t.loads, ['api']);
  assert.deepEqual(t.drops, []);
  assert.deepEqual(t.socket().sent, [{api: true}, {api: false}, {api: true}]);
  assert.equal(t.socket().url, 'wss://devbox.test/api/viewers?viewer=viewer-1');
  assert.equal(t.part.url('/s/f00d/'), '/s/f00d/?viewer=viewer-1');
  assert.equal(t.part.url('/mobile/api?uid=f00d'), '/mobile/api?uid=f00d&viewer=viewer-1');
});

test('a hidden terminal the gateway closed comes back only once the session is free', async () => {
  const t = await linked();
  t.show('hidden');
  t.socket().say({api: 'shown'}, ['api']);
  t.socket().say({api: 'recent'});
  assert.deepEqual([t.loads, t.drops], [['api'], ['api']]);
  t.socket().say({api: 'free'});
  assert.deepEqual(t.loads, ['api', 'api']);
});

test('a phone never connects while hidden, only when shown', async () => {
  const t = await linked({background: false, graceMs: 0});
  t.show('hidden');
  assert.deepEqual(t.drops, []);
  t.socket().say({api: 'shown'}, ['api']);
  t.socket().say({api: 'free'});
  assert.deepEqual(t.loads, ['api']);
  t.show('visible');
  assert.deepEqual(t.loads, ['api', 'api']);
});

test('showing a page connects its terminal although another viewer shows the session', async () => {
  const t = await linked();
  t.show('hidden');
  t.socket().say({api: 'shown'}, ['api']);
  t.show('visible');
  assert.deepEqual(t.loads, ['api', 'api']);
});

test('a terminal closed just before the page was shown is loaded again', async () => {
  const t = await linked();
  t.show('hidden');
  t.show('visible');
  t.socket().say({api: 'shown'}, ['api']);
  assert.deepEqual([t.loads, t.drops], [['api', 'api'], ['api']]);
});

test('a terminal off screen loads only when free, and counts as hidden on a visible page', async () => {
  const t = await page({terminals: {api: true, ui: false}});
  assert.deepEqual(t.loads, ['api']);
  t.socket().open();
  assert.deepEqual(t.socket().sent, [{api: true, ui: false}]);
  t.socket().say({api: 'free', ui: 'recent'});
  assert.deepEqual(t.loads, ['api']);
  t.socket().say({api: 'free', ui: 'free'});
  assert.deepEqual(t.loads, ['api', 'ui']);
});

test('a page opened in the background waits to hear that the session is free', async () => {
  const t = await page({hidden: true});
  t.socket().open();
  assert.deepEqual(t.loads, []);
  t.socket().say({api: 'free'});
  assert.deepEqual(t.loads, ['api']);
});

for (const [name, options] of [
  ['without the feature', {features: ['events-stream']}],
  ['without /api/info', {status: 404}],
]) {
  test(`${name} a hidden page lets its terminals go after the grace, as before`, async () => {
    const t = await page({...options, terminals: {api: true, ui: false}});
    assert.equal(t.sockets.length, 0);
    assert.deepEqual(t.loads, ['api', 'ui']);
    assert.equal(t.part.url('/s/f00d/'), '/s/f00d/');
    t.show('hidden');
    await t.pass(29000);
    assert.deepEqual(t.drops, []);
    await t.pass(1000);
    assert.deepEqual(t.drops, ['api', 'ui']);
    await t.pass(600e3);
    assert.deepEqual(t.loads, ['api', 'ui']);
    t.show('visible');
    assert.deepEqual(t.loads, ['api', 'ui', 'api', 'ui']);
  });
}

test('a phone without the feature lets go at once', async () => {
  const t = await page({features: [], graceMs: 0, background: false});
  t.show('hidden');
  assert.deepEqual(t.drops, ['api']);
});

test('a gateway that does not answer is asked again, and the page works alone meanwhile', async () => {
  const t = await page({status: 503, terminals: {api: true, ui: false}});
  assert.deepEqual(t.loads, ['api']);
  await t.pass(1000);
  assert.deepEqual(t.loads, ['api', 'ui']);
  t.status = 200;
  await t.pass(30000);
  assert.equal(t.sockets.length, 1);
});

test('a socket lost while hidden lets the terminals go after the grace unless it is back in time', async () => {
  const back = await linked();
  back.show('hidden');
  back.socket().lose();
  await back.pass(1000);
  back.socket().open();
  back.socket().say({api: 'free'});
  await back.pass(60000);
  assert.deepEqual(back.drops, []);
  const lost = await linked();
  lost.show('hidden');
  lost.socket().lose();
  await lost.pass(30000);
  assert.deepEqual(lost.drops, ['api']);
});

test('terminals are loaded again when the page is shown after its socket was lost', async () => {
  const t = await linked();
  t.show('hidden');
  t.socket().lose();
  t.show('visible');
  assert.deepEqual([t.loads, t.drops], [['api', 'api'], ['api']]);
});

test('a page that slept hears of its lost socket only after it is shown, and loads again', async () => {
  const slept = await linked();
  slept.show('hidden');
  slept.time += 600e3; // suspended: no timer ran
  slept.show('visible');
  slept.socket().lose();
  assert.deepEqual([slept.loads, slept.drops], [['api', 'api'], ['api']]);
  const awake = await linked();
  awake.socket().lose(); // a gateway restart in front of the user: the terminal reconnects by itself
  assert.deepEqual(awake.drops, []);
});

test('back after the gateway forgot the viewer, only what is off screen is loaded again', async () => {
  const t = await linked({terminals: {api: true, ui: false}});
  t.socket().lose();
  t.time += 40000;
  await t.pass(0);
  t.socket().open();
  t.socket().say({api: 'free', ui: 'free'});
  assert.deepEqual(t.drops, ['ui']);
  assert.deepEqual(t.loads, ['api', 'ui', 'ui']);
});

test('leaving the page releases everything at once, and coming back from the cache connects again', async () => {
  const t = await linked();
  const first = t.socket();
  t.win.emit('pagehide');
  assert.deepEqual(first.sent.at(-1), {});
  assert.equal(first.readyState, 3);
  assert.deepEqual(t.drops.length > 0 && t.loaded.size, 0);
  assert.equal(t.part.mayAttach('api'), false);
  t.win.emit('pageshow');
  assert.deepEqual(t.loads, ['api', 'api']);
  assert.equal(t.sockets.length, 2);
});

test('an unchanged report is not sent twice', async () => {
  const t = await linked();
  t.set({api: true});
  t.set({api: true});
  assert.equal(t.socket().sent.length, 1);
});

test('dispose stops the socket, the timers and the listeners', async () => {
  const t = await linked();
  t.show('hidden');
  t.viewer.dispose();
  assert.equal(t.socket().readyState, 3);
  assert.equal(t.timers.size, 0);
  assert.equal(t.doc.count() + t.win.count(), 0);
  await t.pass(60000);
  assert.equal(t.sockets.length, 1);
  assert.deepEqual(t.drops, []);
});
