import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const {ATTENTION} = await ui('fixtures/data.js');
const {
  attentionCommand,
  attentionError,
  runSessionAction,
  killSession,
  succeedSession,
  restartSession,
  loadKillImpact,
} = await ui('session/session-actions.js');
const {createFromForm} = await ui('session/new-session.js');
const {saveSettingChange} = await ui('session/session-settings.js');

const s = {name: 'api-auth', uid: 'u1', attention: ATTENTION.prReady};
const pm = {name: 'pm-web', uid: 'pm1'};

function fakeCalls(reply = {}) {
  const sent = [];
  const overrides = {};
  const calls = new Proxy(
    {},
    {
      set(_, name, fn) {
        overrides[name] = fn;
        return true;
      },
      get(_, name) {
        return async (...args) => {
          sent.push([name, ...args]);
          if (overrides[name]) return overrides[name](...args);
          const value = typeof reply === 'function' ? reply(name) : reply[name];
          return value === undefined ? {} : value;
        };
      },
    },
  );
  return {calls, sent};
}

async function noFetch(run) {
  const saved = globalThis.fetch;
  globalThis.fetch = async () => {
    throw new Error('fetch must not be called');
  };
  try {
    return await run();
  } finally {
    globalThis.fetch = saved;
  }
}

test('attention actions call attention with the session and body', async () => {
  await noFetch(async () => {
    const {calls, sent} = fakeCalls();
    assert.equal(await runSessionAction('dismiss', s, {calls}), true);
    assert.equal(sent[0][0], 'attention');
    assert.equal(sent[0][1], s);
    assert.deepEqual(sent[0][2], {action: 'dismiss', base_rev: 3});
  });
});

test('Nudge messages the session and Tell PM messages the resolved PM session', async () => {
  await noFetch(async () => {
    const {calls, sent} = fakeCalls();
    assert.equal(await runSessionAction('nudge', s, {calls}), true);
    assert.equal(sent[0][0], 'message');
    assert.equal(sent[0][1], s);
    assert.equal(sent[0][2].to, 'pm');

    sent.length = 0;
    assert.equal(await runSessionAction('tellPm', s, {calls, pm}), true);
    assert.equal(sent[0][0], 'message');
    assert.equal(sent[0][1], pm);
    assert.match(sent[0][2].body, /^api-auth is done/);
  });
});

test('a bare PM name becomes a session with that name', async () => {
  await noFetch(async () => {
    const {calls, sent} = fakeCalls();
    await attentionCommand('tellPm', s, {pm: 'pm-web', calls});
    assert.deepEqual(sent[0][1], {name: 'pm-web'});
  });
});

test('Open and Terminal call openSession with the session and what to open', async () => {
  await noFetch(async () => {
    const {calls} = fakeCalls();
    const opened = [];
    const openSession = (session, what) => opened.push([session, what]);
    assert.equal(await runSessionAction('open', s, {calls, openSession}), true);
    assert.equal(await runSessionAction('terminal', s, {calls, openSession}), true);
    assert.deepEqual(opened, [
      [s, 'view'],
      [s, 'terminal'],
    ]);
  });
});

test('Hand off releases the lease before typing the prompt', async () => {
  await noFetch(async () => {
    const order = [];
    const {calls, sent} = fakeCalls();
    calls.input = async () => {
      order.push('input');
    };
    const beforeInput = async (session) => {
      order.push('before');
      assert.equal(session, s);
    };
    assert.equal(await runSessionAction('handoff', s, {calls, beforeInput}), true);
    assert.deepEqual(order, ['before', 'input']);
    assert.equal(sent[0][1], s);
    assert.match(sent[0][2].text, /devbox-handoff/);
  });
});

test('Restart reconnects with force and lets same-named sessions with different uids run together', async () => {
  await noFetch(async () => {
    const gates = [];
    const calls = {
      reconnect: (session, body) => {
        gates.push({session, body});
        return new Promise((resolve) => (session.resolve = resolve));
      },
    };
    const inflight = new Set();
    const one = {name: 'a', uid: '1'};
    const two = {name: 'a', uid: '2'};
    const first = restartSession(one, calls, inflight);
    const second = restartSession(two, calls, inflight);
    assert.equal(gates.length, 2);
    assert.deepEqual(
      gates.map((g) => g.body),
      [{force: true}, {force: true}],
    );
    one.resolve();
    two.resolve();
    assert.deepEqual(await Promise.all([first, second]), [true, true]);
    assert.equal(inflight.size, 0);

    const busy = new Set(['1']);
    assert.equal(await restartSession(one, calls, busy), false);
    assert.equal(gates.length, 2);
  });
});

test('Kill and Succeed use their own calls', async () => {
  await noFetch(async () => {
    const {calls, sent} = fakeCalls();
    await killSession(s, calls);
    assert.equal(sent[0][0], 'kill');
    assert.equal(sent[0][1], s);

    sent.length = 0;
    const order = [];
    calls.input = async () => {
      order.push('input');
    };
    const beforeInput = async () => order.push('before');
    await succeedSession(s, {calls, beforeInput});
    assert.deepEqual(order, ['before', 'input']);
    assert.equal(sent[0][1], s);
    assert.match(sent[0][2].text, /Hand off to a new session/);
  });
});

test('creating a session sends the form request and opens its view', async () => {
  await noFetch(async () => {
    const {calls, sent} = fakeCalls({createSession: {name: 'new one'}});
    const opened = [];
    const session = await createFromForm(
      {name: 'new one', environment: 'local', agent: '', cwd: ''},
      {calls, openSession: (session, what) => opened.push([session, what])},
    );
    assert.deepEqual(session, {name: 'new one'});
    assert.deepEqual(sent[0], [
      'createSession',
      {path: '/api/sessions', body: {name: 'new one', environment: 'local'}},
    ]);
    assert.deepEqual(opened, [[{name: 'new one'}, 'view']]);
  });
});

test('saving a setting calls saveSetting and keeps HTTP and network errors distinct', async () => {
  await noFetch(async () => {
    const request = {path: '/api/sessions/a/meta', options: {method: 'PATCH', body: '{}'}};
    const {calls, sent} = fakeCalls();
    assert.deepEqual(await saveSettingChange(s, request, calls), {});
    assert.deepEqual(sent[0], ['saveSetting', s, request]);

    const stale = {
      saveSetting: async () => {
        throw Object.assign(new Error('stale base_rev'), {status: 409});
      },
    };
    assert.deepEqual(await saveSettingChange(s, request, stale), {error: 'stale base_rev'});

    const offline = {
      saveSetting: async () => {
        throw new TypeError('offline');
      },
    };
    assert.deepEqual(await saveSettingChange(s, request, offline), {error: 'could not reach devbox'});
  });
});

test('kill impact reads the needs and session list through calls', async () => {
  await noFetch(async () => {
    const all = [{name: 'api-auth', pr_list: [{ref: 'acme/web#12', lifecycle: 'open', checks: 'SUCCESS'}]}];
    const {calls, sent} = fakeCalls({
      openNeeds: {
        items: [
          {id: 'n1', state: 'open'},
          {id: 'n2', state: 'closed'},
        ],
      },
      listSessions: all,
    });
    const impact = await loadKillImpact(s, calls);
    assert.deepEqual(sent[0], ['openNeeds', s]);
    assert.deepEqual(sent[1], ['listSessions']);
    assert.deepEqual(impact.needs, [{id: 'n1', state: 'open'}]);
    assert.equal(impact.prs.length, 1);
    assert.deepEqual(impact.sessions, all);
  });
});

test('a 409 from attention still says that the session changed', async () => {
  await noFetch(async () => {
    const calls = {
      attention: async () => {
        throw Object.assign(new Error('stale base_rev'), {status: 409});
      },
    };
    await assert.rejects(runSessionAction('dismiss', s, {calls}), (e) => {
      assert.equal(attentionError(e), 'This session changed since the page loaded; it now shows the latest.');
      return true;
    });
  });
});
