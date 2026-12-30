import test from 'node:test';
import assert from 'node:assert/strict';
import {fileURLToPath} from 'node:url';
import {resolve} from 'node:path';
import extension, {EXTENSION_VERSION, install, isActive} from '../../app/devbox/agents/pi_extension.js';

const SELF = fileURLToPath(new URL('../../app/devbox/agents/pi_extension.js', import.meta.url));
const ENV = {
  DEVBOX_SESSION: 's1',
  ZELLIJ_PANE_ID: '3',
  DEVBOX_PI_BRIDGE: '["devbox-status"]',
};

function fakePi() {
  const handlers = {};
  const sent = [];
  return {
    handlers,
    sent,
    on(name, fn) {
      handlers[name] = fn;
    },
    async sendMessage(message) {
      sent.push(message);
    },
  };
}

function fakeBridge(results = {}) {
  const calls = [];
  const run = (args, input) => {
    calls.push([args, input]);
    const name = args[0] === 'pi-event' ? 'event' : `boundary:${args[2]}`;
    return typeof results[name] === 'function' ? results[name](args, input) : (results[name] ?? null);
  };
  return {run, calls};
}

function context(extra = {}) {
  return {
    cwd: '/repo',
    model: {provider: 'openrouter', id: 'model-a'},
    sessionManager: {
      getSessionId: () => 'abc-123',
      getSessionFile: () => '/tmp/pi-session.jsonl',
    },
    ...extra,
  };
}

function events(calls) {
  return calls.filter(([args]) => args[0] === 'pi-event').map(([, input]) => input);
}

function boundaries(calls) {
  return calls.filter(([args]) => args[0] === 'pi-boundary');
}

test('activation requires the devbox launch marker, pane id and our extension path', () => {
  assert.equal(isActive(ENV, ['node', 'pi', SELF], SELF), true);
  assert.equal(isActive(ENV, ['node', 'pi', SELF.split('/').pop()], SELF), true);
  assert.equal(isActive(ENV, ['node', 'pi', '/some/other/extension.js'], SELF), false);
  assert.equal(isActive(ENV, ['node', 'pi'], SELF), false);
  assert.equal(isActive({...ENV, DEVBOX_SESSION: ''}, ['node', 'pi', SELF], SELF), false);
  assert.equal(isActive({...ENV, ZELLIJ_PANE_ID: 'abc'}, ['node', 'pi', SELF], SELF), false);
  assert.equal(isActive({...ENV, DEVBOX_PI_BRIDGE: ''}, ['node', 'pi', SELF], SELF), false);
  assert.equal(isActive(ENV, ['node', 'pi', resolve(SELF)], SELF), true);
});

test('install is inert outside a devbox session', () => {
  const pi = fakePi();
  const bridge = fakeBridge();
  assert.equal(install(pi, {env: {}, argv: ['pi'], self: SELF, bridge: bridge.run}), false);
  assert.deepEqual(Object.keys(pi.handlers), []);
  assert.equal(bridge.calls.length, 0);
});

test('session start reports the event and injects the boundary text without blocking on a failed send', async () => {
  const pi = fakePi();
  pi.sendMessage = async () => {
    throw new Error('closed');
  };
  const bridge = fakeBridge({event: {ok: true}, 'boundary:start': {text: 'hello', hold: false, delivered: [1]}});
  assert.equal(install(pi, {env: ENV, argv: [SELF], self: SELF, bridge: bridge.run}), true);
  await pi.handlers.session_start({}, context());
  assert.deepEqual(events(bridge.calls), [
    {
      v: 1,
      kind: 'session_start',
      extension_version: EXTENSION_VERSION,
      session_id: 'abc-123',
      transcript_path: '/tmp/pi-session.jsonl',
      cwd: '/repo',
      model: 'openrouter/model-a',
      provider: 'openrouter',
    },
  ]);
  assert.deepEqual(boundaries(bridge.calls)[0], [
    ['pi-boundary', '--boundary', 'start'],
    {
      session_id: 'abc-123',
      transcript_path: '/tmp/pi-session.jsonl',
      cwd: '/repo',
      model: 'openrouter/model-a',
      provider: 'openrouter',
    },
  ]);

  const pi2 = fakePi();
  install(pi2, {env: ENV, argv: [SELF], self: SELF, bridge: bridge.run});
  await pi2.handlers.session_start({}, context());
  assert.deepEqual(pi2.sent, [{customType: 'devbox-messages', content: 'hello', display: false}]);
});

test('prompt boundary injects only when there is text', () => {
  const pi = fakePi();
  let result = {text: 'waiting', hold: false, delivered: [2]};
  const bridge = {run: (args) => (args[0] === 'pi-boundary' ? result : null), calls: []};
  install(pi, {env: ENV, argv: [SELF], self: SELF, bridge: bridge.run});
  assert.deepEqual(pi.handlers.before_agent_start({}, context()), {
    message: {customType: 'devbox-messages', content: 'waiting', display: false},
  });
  result = {text: '', hold: false, delivered: []};
  assert.equal(pi.handlers.before_agent_start({}, context()), undefined);
  result = null;
  assert.equal(pi.handlers.before_agent_start({}, context()), undefined);
});

test('tool activity skips nested tool calls and reports failures with a bounded error', () => {
  const pi = fakePi();
  const bridge = fakeBridge({event: {ok: true}});
  install(pi, {env: ENV, argv: [SELF], self: SELF, bridge: bridge.run});
  const ctx = context();
  pi.handlers.tool_execution_start({toolName: 'bash'}, ctx);
  pi.handlers.tool_execution_start({toolName: 'read', parentToolCallId: 'p1'}, ctx);
  pi.handlers.tool_execution_end({toolName: 'bash', isError: true, result: {errorMessage: 'exit 1'}}, ctx);
  pi.handlers.tool_execution_end({toolName: 'read', isError: false}, ctx);
  pi.handlers.tool_execution_end({toolName: 'write', isError: true, parentToolCallId: 'p1'}, ctx);
  assert.deepEqual(
    events(bridge.calls).map((event) => [event.kind, event.tool, event.failed, event.error]),
    [
      ['tool_start', 'bash', undefined, undefined],
      ['tool_end', 'bash', true, 'exit 1'],
      ['tool_end', 'read', false, undefined],
    ],
  );
});

test('tool result content arrays and strings supply the error text', () => {
  const pi = fakePi();
  const bridge = fakeBridge({event: {ok: true}});
  install(pi, {env: ENV, argv: [SELF], self: SELF, bridge: bridge.run});
  const ctx = context();
  pi.handlers.tool_execution_end(
    {toolName: 'bash', isError: true, result: {content: [{type: 'text', text: 'bad'}]}},
    ctx,
  );
  pi.handlers.tool_execution_end({toolName: 'bash', isError: true, result: 'plain'}, ctx);
  assert.deepEqual(
    events(bridge.calls).map((event) => event.error),
    ['bad', 'plain'],
  );
});

test('turn end carries the first summary line and aborted turns carry none', () => {
  const pi = fakePi();
  const bridge = fakeBridge({event: {ok: true}});
  install(pi, {env: ENV, argv: [SELF], self: SELF, bridge: bridge.run});
  const ctx = context();
  pi.handlers.agent_start({}, ctx);
  pi.handlers.turn_end({message: {content: [{type: 'text', text: '  first line \nsecond'}]}});
  pi.handlers.agent_settled({aborted: false}, ctx);
  pi.handlers.agent_settled({aborted: false}, ctx);
  pi.handlers.turn_end({message: {content: 'only line'}});
  pi.handlers.agent_settled({aborted: true}, ctx);
  pi.handlers.session_compact({reason: 'manual'}, ctx);
  pi.handlers.model_select({model: {provider: 'openrouter', id: 'other-model'}}, ctx);
  assert.deepEqual(
    events(bridge.calls).map((event) => [event.kind, event.outcome, event.summary]),
    [
      ['turn_start', undefined, undefined],
      ['turn_end', 'completed', 'first line'],
      ['turn_end', 'completed', ''],
      ['turn_end', 'aborted', ''],
      ['compact', undefined, undefined],
      ['model', undefined, undefined],
    ],
  );
  assert.equal(events(bridge.calls).at(-1).model, 'openrouter/other-model');
  assert.equal(events(bridge.calls)[4].reason, 'manual');
});

test('settle holds only on an urgent message, keeps earlier entries and asks Pi to continue', () => {
  const pi = fakePi();
  let result = {text: 'quiet', hold: false, delivered: []};
  const bridge = {run: (args) => (args[0] === 'pi-boundary' ? result : null), calls: []};
  install(pi, {env: ENV, argv: [SELF], self: SELF, bridge: bridge.run});
  const earlier = [{type: 'message', id: 1}];
  assert.equal(pi.handlers.agent_before_settle({entries: earlier}, context()), undefined);
  result = {text: 'urgent', hold: true, delivered: [3]};
  assert.deepEqual(pi.handlers.agent_before_settle({entries: earlier}, context()), {
    entries: [
      {type: 'message', id: 1},
      {type: 'custom_message', customType: 'devbox-messages', content: 'urgent', display: false},
    ],
    continue: true,
  });
  assert.equal(earlier.length, 1);
  result = {text: 'urgent', hold: true, delivered: [3]};
  assert.deepEqual(pi.handlers.agent_before_settle({}, context()).entries.length, 1);
});

test('session shutdown reports session end only for quit', () => {
  const pi = fakePi();
  const bridge = fakeBridge({event: {ok: true}});
  install(pi, {env: ENV, argv: [SELF], self: SELF, bridge: bridge.run});
  pi.handlers.session_shutdown({reason: 'reload'}, context());
  pi.handlers.session_shutdown({reason: 'quit'}, context());
  assert.deepEqual(
    events(bridge.calls).map((event) => event.kind),
    ['session_end'],
  );
});

test('a throwing or silent bridge never fails a handler', async () => {
  const pi = fakePi();
  const bridge = {
    run() {
      throw new Error('bridge down');
    },
  };
  assert.equal(install(pi, {env: ENV, argv: [SELF], self: SELF, bridge: bridge.run}), true);
  const ctx = context();
  await pi.handlers.session_start({}, ctx);
  pi.handlers.before_agent_start({}, ctx);
  pi.handlers.tool_execution_start({toolName: 'bash'}, ctx);
  pi.handlers.tool_execution_end({toolName: 'bash', isError: true}, ctx);
  pi.handlers.turn_end({message: {content: 'ok'}});
  pi.handlers.agent_settled({}, ctx);
  pi.handlers.session_shutdown({reason: 'quit'}, ctx);
  assert.equal(pi.sent.length, 0);
});

test('the default bridge treats a bad command or non-JSON output as no bridge', async () => {
  for (const command of [
    'not json',
    JSON.stringify([process.execPath, '-e', 'process.exit(1)']),
    JSON.stringify([process.execPath, '-e', 'console.log("not json")']),
    JSON.stringify([process.execPath, '-e', 'console.log("null")']),
    JSON.stringify(['/nonexistent/devbox-status']),
    JSON.stringify([123]),
  ]) {
    const pi = fakePi();
    const env = {...ENV, DEVBOX_PI_BRIDGE: command};
    assert.equal(install(pi, {env, argv: [SELF], self: SELF}), true);
    await pi.handlers.session_start({}, context());
    assert.equal(pi.handlers.before_agent_start({}, context()), undefined);
    assert.equal(pi.sent.length, 0);
  }
});

test('the default bridge passes JSON to the command and reads its JSON answer', () => {
  const script =
    'let s="";process.stdin.on("data",c=>s+=c).on("end",()=>{const input=JSON.parse(s);' +
    'console.log(JSON.stringify({text:input.args ? "bad" : "from bridge",hold:false,delivered:[]}));});';
  const env = {...ENV, DEVBOX_PI_BRIDGE: JSON.stringify([process.execPath, '-e', script])};
  const pi = fakePi();
  assert.equal(install(pi, {env, argv: [SELF], self: SELF}), true);
  assert.deepEqual(pi.handlers.before_agent_start({}, context()), {
    message: {customType: 'devbox-messages', content: 'from bridge', display: false},
  });
});

test('the default export installs against the process environment only when active', () => {
  const pi = fakePi();
  assert.equal(typeof extension, 'function');
  const before = process.env.DEVBOX_SESSION;
  delete process.env.DEVBOX_SESSION;
  try {
    assert.equal(extension(pi), false);
  } finally {
    if (before !== undefined) process.env.DEVBOX_SESSION = before;
  }
});
