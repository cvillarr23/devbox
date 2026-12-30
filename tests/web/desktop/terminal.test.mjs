// The desktop app's terminal: what it says, sends and refuses. The Rust core has its own tests, and xterm.js
// needs a browser.
import assert from 'node:assert/strict';
import test from 'node:test';
import '../ui/_load.mjs';

const load = (name) => import(new URL(`../../../desktop/app/ui/terminal/${name}`, import.meta.url).href);
const {createFlow} = await load('flow-model.js');
const {oneAtATime} = await load('one-at-a-time.js');
const {fitGrid, isOnlyMark, isOver, overlayOf, withoutTerminal} = await load('pane-model.js');
const {clipboardAction, copiedText} = await load('clipboard-model.js');
const {connectTerminal} = await load('session-terminal.js');
const {medianStep} = await load('../frame-time.js');
const {fontStack, parseFontSize} = await load('settings-model.js');

const bytes = (text) => new TextEncoder().encode(text);
const settle = () => new Promise((resolve) => setTimeout(resolve));
const BATCH = 100000;

test('output pauses above 10 waiting batches and goes on below 4', () => {
  const asked = [];
  const flow = createFlow((paused) => asked.push(paused));
  assert.equal(flow.count(BATCH - 1), undefined);
  const drawn = [flow.count(1)];
  while (drawn.length < 10) drawn.push(flow.count(BATCH));
  assert.deepEqual(asked, []);
  drawn.push(flow.count(BATCH));
  assert.deepEqual(asked, [true]);
  for (const done of drawn.splice(0, 7)) done();
  assert.deepEqual(asked, [true]);
  drawn.pop()();
  assert.deepEqual(asked, [true, false]);
});

test('calls never overlap, and what is typed meanwhile goes together', async () => {
  const sent = [];
  let finish;
  const type = oneAtATime(
    (text) => {
      sent.push(text);
      return new Promise((resolve) => (finish = resolve));
    },
    (a, b) => a + b,
  );
  for (const key of 'abc') type(key);
  assert.deepEqual(sent, ['a']);
  finish();
  await settle();
  assert.deepEqual(sent, ['a', 'bc']);
});

test('a refused call does not stop the next ones', async (t) => {
  t.mock.method(console, 'error', () => {});
  const sent = [];
  const send = oneAtATime(
    async (value) => {
      sent.push(value);
      throw new Error('refused');
    },
    (_, next) => next,
  );
  send(1);
  await settle();
  send(2);
  await settle();
  assert.deepEqual(sent, [1, 2]);
});

test('a hidden pane has no size', () => {
  const cell = {width: 8, height: 16};
  assert.deepEqual(fitGrid({width: 645, height: 330}, cell), {columns: 80, rows: 20});
  assert.equal(fitGrid({width: 0, height: 0}, cell), null);
  assert.equal(fitGrid({width: 640, height: 320}, {width: 0, height: 0}), null);
});

test('the overlay goes only when the terminal is live, and only a disconnected session offers Reconnect', () => {
  assert.equal(overlayOf({kind: 'open', live: true}, 'Work'), null);
  assert.equal(overlayOf({kind: 'open', live: false}, 'Work').text, 'Connecting…');
  assert.equal(overlayOf({kind: 'gateway-away'}, 'Work').text, 'Waiting for Work…');
  const kinds = [
    'connecting',
    'open',
    'retrying',
    'gateway-away',
    'starting',
    'disconnected',
    'ended',
    'removed',
    'failed',
  ];
  assert.deepEqual(
    kinds.filter((kind) => overlayOf({kind}, 'Work').canReconnect),
    ['disconnected'],
  );
});

test('a terminal that can’t be opened says why', () => {
  const problem = {kind: 'invalid', reason: 'an empty name'};
  assert.match(overlayOf({kind: 'failed', problem}, 'Work').text, /can’t be opened\. .*an empty name/);
  assert.match(overlayOf({kind: 'failed', problem: 'refused'}, 'Work').text, /refused/);
});

test('an ended pane stays while it is the current one, even behind Settings, and a left-out one always goes', () => {
  assert.equal(isOver({kind: 'ended'}, true), false);
  assert.equal(isOver({kind: 'ended'}, false), true);
  assert.equal(isOver({kind: 'let-go'}, false), false);
  assert.equal(isOver({kind: 'left-out'}, true), true);
  assert.equal(isOver({kind: 'left-out'}, false), true);
});

test('taking away the current pane clears current, so the welcome can show', () => {
  const a = {gateway: 'one', uid: 'a'};
  const b = {gateway: 'two', uid: 'b'};
  const closedCurrent = withoutTerminal({sessions: [a, b], current: a}, 'one/a');
  assert.equal(closedCurrent.current, null);
  assert.deepEqual(closedCurrent.sessions, [b]);
  const closedOther = withoutTerminal({sessions: [a, b], current: b}, 'one/a');
  assert.equal(closedOther.current, b);
  assert.deepEqual(closedOther.sessions, [b]);
});

test('the core hears only when the terminal is shown or hidden', async () => {
  const {terminal, sent} = connect();
  for (const shown of [true, false, false, true]) terminal.setShown(shown);
  await settle();
  terminal.setShown(true);
  await settle();
  assert.deepEqual(sent.filter(([name]) => name === 'show').at(-1), ['show', 7, true]);
  assert.ok(sent.length <= 2);
});

test('the mode mark is not a screen', () => {
  assert.ok(isOnlyMark(bytes('\x1b]7075;live\x07')));
  assert.ok(!isOnlyMark(bytes('\x1b]7075;live\x07$ ')));
  assert.ok(!isOnlyMark(bytes('$ ')));
});

test('a program can copy text but never read the clipboard', () => {
  assert.equal(copiedText('c;' + Buffer.from('naïve ✓').toString('base64')), 'naïve ✓');
  for (const refused of ['c;?', 'c;', 'c;%%%', 'c;/w=='])
    assert.equal(copiedText(refused), null, `${refused} copies nothing`);
});

test('Ctrl+Shift+C and V are the clipboard’s, except on macOS', () => {
  const key = {type: 'keydown', code: 'KeyV', ctrlKey: true, shiftKey: true};
  assert.equal(clipboardAction(key, false), 'paste');
  assert.equal(clipboardAction({...key, code: 'KeyC'}, false), 'copy');
  assert.equal(clipboardAction({...key, shiftKey: false}, false), null, 'Ctrl+V belongs to the program');
  assert.equal(clipboardAction(key, true), null);
});

/** A terminal on a fake core and surface. LOG has what reached the surface, SENT what reached the core. */
function connect() {
  const log = [];
  const sent = [];
  const states = [];
  const drawing = [];
  const call =
    (name) =>
    async (...args) =>
      void sent.push([name, ...args]);
  const made = {log, sent, states, drawing};
  const core = {
    open: async (asked, handlers) => {
      Object.assign(made, handlers, {asked});
      return 7;
    },
    ...Object.fromEntries(['input', 'resize', 'pause', 'show', 'close'].map((name) => [name, call(name)])),
  };
  const surface = {
    setTyping: (on) => log.push(on ? 'typing on' : 'typing off'),
    startAgain: () => log.push('start again'),
    write: (data, drawn) => {
      log.push(data.length < 100 ? new TextDecoder().decode(data) : 'much');
      if (drawn) drawing.push(drawn);
    },
  };
  const session = {gateway: 'one', uid: 'u1'};
  const size = {columns: 80, rows: 24};
  made.terminal = connectTerminal({core, surface, session, size, onState: (state) => states.push(state)});
  return made;
}

test('the old screen stays, without typing, until the new one arrives', async () => {
  const pane = connect();
  assert.deepEqual(pane.asked, {gateway: 'one', uid: 'u1', columns: 80, rows: 24});
  pane.onState({kind: 'open', connection: 1});
  pane.onOutput(bytes('first'));
  pane.log.length = 0;

  pane.onState({kind: 'retrying'});
  pane.terminal.type('lost');
  pane.onState({kind: 'open', connection: 2});
  pane.onOutput(bytes('\x1b]7075;live\x07'));
  assert.ok(!pane.log.includes('start again'));
  assert.equal(pane.states.at(-1).live, false);

  pane.onOutput(bytes('second'));
  assert.deepEqual(pane.log.slice(-3), ['typing on', 'start again', 'second']);
  assert.equal(pane.states.at(-1).live, true);
  pane.terminal.type('kept');
  await settle();
  assert.deepEqual(pane.sent, [['input', 7, 'kept']]);
});

test('an older connection’s output can’t lift a pause of the new one', async () => {
  const pane = connect();
  const flood = () => {
    for (let i = 0; i < 11; i++) pane.onOutput(new Uint8Array(BATCH).fill(65));
  };
  pane.onState({kind: 'open', connection: 1});
  flood();
  await settle();
  pane.onState({kind: 'open', connection: 2});
  flood();
  for (const drawn of pane.drawing.slice(0, 11)) drawn();
  await settle();
  assert.deepEqual(pane.sent, [
    ['pause', 7, 1, true],
    ['pause', 7, 2, true],
  ]);
});

/** Lets the queue send everything that waits, one call after the other. */
const drain = async () => {
  for (let i = 0; i < 10; i++) await settle();
};

test('keys and sizes keep their order, and the answer to a mode goes alone', async () => {
  const pane = connect();
  pane.onState({kind: 'open', connection: 1});
  pane.onOutput(bytes('$'));
  pane.terminal.type('first'); // goes out at once
  pane.terminal.type('a');
  pane.terminal.type('b');
  pane.terminal.resize({columns: 90, rows: 24});
  pane.terminal.resize({columns: 100, rows: 24});
  pane.terminal.type('c');
  pane.terminal.modeReady(null);
  pane.terminal.type('d');
  await drain();
  assert.deepEqual(pane.sent, [
    ['input', 7, 'first'],
    ['input', 7, 'ab'],
    ['resize', 7, {columns: 100, rows: 24}],
    ['input', 7, 'c'],
    ['input', 7, '\x1b]7075;ready\x07'],
    ['input', 7, 'd'],
  ]);
});

test('back from view-only the size goes out again, though it is the same', async () => {
  const pane = connect();
  const size = {columns: 80, rows: 24};
  pane.onState({kind: 'open', connection: 1});
  pane.onOutput(bytes('$'));
  pane.terminal.resize(size);
  pane.terminal.modeReady(null);
  pane.terminal.wake();
  pane.terminal.wake();
  pane.terminal.modeReady(size);
  await drain();
  assert.deepEqual(pane.sent, [
    ['input', 7, '\x1b]7075;ready\x07'],
    ['input', 7, '\x1b]7075;wake\x07'],
    ['resize', 7, size],
    ['input', 7, '\x1b]7075;ready\x07'],
  ]);
});

test('a font size is a whole number in range, and typed fonts can’t break the CSS', () => {
  assert.equal(parseFontSize('14'), 14);
  for (const wrong of ['', '1', '41', '13.5', 'big']) assert.equal(parseFontSize(wrong), null, wrong);
  assert.equal(fontStack('', 'monospace'), 'monospace');
  assert.equal(fontStack('Fira Code, "Menlo", ', 'monospace'), '"Fira Code", "Menlo", monospace');
});

test('a closed terminal draws and sends nothing more', async () => {
  const pane = connect();
  pane.onState({kind: 'open', connection: 1});
  pane.onOutput(bytes('$'));
  pane.terminal.type('x');
  pane.terminal.close();
  const drawn = pane.log.length;
  pane.onOutput(bytes('late'));
  await settle();
  assert.equal(pane.log.length, drawn);
  assert.deepEqual(pane.sent, [['close', 7]]);
});

test('the time between frames is the usual one, not that of a hiccup', () => {
  assert.equal(medianStep([0, 8, 16, 116, 124]), 8);
  assert.equal(medianStep([5]), null);
});
