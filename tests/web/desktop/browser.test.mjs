// The desktop app's Browser pane: the connection to a gateway's screen, what the pane says and offers, and
// what the window makes of the pages that agents open. The Rust core has its own tests, and noVNC is a stand-in.
import assert from 'node:assert/strict';
import {registerHooks} from 'node:module';
import test from 'node:test';
import {ui} from '../ui/_load.mjs';
import {installDom} from '../pages/_dom.mjs';

const FAKE_RFB = `
globalThis.novncLoaded = true;
export default class {
  constructor(host, channel) {
    this.channel = channel;
    this.listeners = {};
    this.focused = 0;
    globalThis.screens.push(this);
  }
  addEventListener(name, fn) { this.listeners[name] = fn; }
  focus() { this.focused += 1; }
  disconnect() { this.gone = true; this.channel.close(); }
}`;
registerHooks({
  resolve: (specifier, context, next) =>
    specifier === '/static/vendor/novnc/core/rfb.js'
      ? {url: `data:text/javascript,${encodeURIComponent(FAKE_RFB)}`, format: 'module', shortCircuit: true}
      : next(specifier, context),
});

const load = (name) => import(new URL(`../../../desktop/app/ui/${name}`, import.meta.url).href);
const {html} = await ui('base/html.js');
const {options, render} = await import('preact');
const {screenChannel} = await load('browser/channel.js');
const {releaseOnLeave} = await load('browser/held-keys.js');
const {connectScreen} = await load('browser/screen-connection.js');
const model = await load('browser/browser-model.js');
const {BrowserPane} = await load('browser/pane.js');
const {useBrowser} = await load('browser/use-browser.js');
const layouts = await load('layout/layout-model.js');
const {cellsOf} = await load('layout/cells.js');
const {BrowserToasts} = await load('browser/browser-toasts.js');

options.requestAnimationFrame = (flush) => setImmediate(flush);
const settled = async () => {
  for (let turn = 0; turn < 8; turn++) await new Promise((resolve) => setImmediate(resolve));
};
const bytes = (...values) => new Uint8Array(values);

// First in the file: a pane in a later test loads noVNC for all that follow.
test('noVNC is not part of the start of the window, because it tries a video decoder while it loads', () => {
  assert.equal(globalThis.novncLoaded, undefined);
});

test('the channel is what noVNC accepts, and keeps the bytes of a buffer that is used again', () => {
  const sent = [];
  const {channel, receive, end} = screenChannel((data) => sent.push([...data]));
  for (const name of ['send', 'close', 'binaryType', 'onerror', 'onmessage', 'onopen', 'protocol', 'readyState'])
    assert.ok(Object.keys(channel).includes(name), name);
  assert.equal(channel.readyState, 'open');

  const buffer = bytes(1, 2, 3);
  let kept;
  const keeping = screenChannel((data) => (kept = data));
  keeping.channel.send(buffer.subarray(0, 2));
  buffer.fill(9);
  assert.deepEqual([...kept], [1, 2]);

  const got = [];
  let closed = 0;
  channel.onmessage = ({data}) => got.push([...new Uint8Array(data)]);
  channel.onclose = () => (closed += 1);
  receive(bytes(7).buffer);
  end();
  end();
  assert.deepEqual(got, [[7]]);
  assert.equal(closed, 1);
  assert.equal(channel.readyState, 'closed');
  channel.send(bytes(1));
  assert.deepEqual(sent, []);
});

test('keys that are down when the screen loses the keyboard are let go of', () => {
  const host = installDom('https://devbox.example.com/', 'app');
  const released = [];
  releaseOnLeave(host, (key) => released.push(key));
  const {keydown, keyup, focusout} = host.listeners;
  keydown({code: 'ControlLeft', key: 'Control'});
  keydown({code: 'ShiftLeft', key: 'Shift'});
  keydown({code: 'KeyA', key: 'A'});
  keyup({code: 'KeyA', key: 'A'});
  focusout();
  assert.deepEqual(released, [
    {code: 'ControlLeft', key: 'Control'},
    {code: 'ShiftLeft', key: 'Shift'},
  ]);
  focusout();
  assert.equal(released.length, 2);
});

/** A core whose one connection the test drives. */
function fakeCore() {
  const core = {sent: [], closed: [], opened: 0};
  core.open = async (gateway, handlers) => {
    Object.assign(core, {gateway, ...handlers});
    core.opened += 1;
    return core.opened;
  };
  core.send = async (pane, data) => core.sent.push([pane, ...data]);
  core.close = async (pane) => core.closed.push(pane);
  return core;
}

async function connected(core) {
  const states = [];
  const drawn = [];
  const draw = (channel, onEnd) => {
    const screen = {channel, onEnd, gone: false, disconnect: () => (screen.gone = true)};
    drawn.push(screen);
    return screen;
  };
  const load = async () => draw;
  const connection = connectScreen({core, gateway: 'g1', load, onState: (state) => states.push(state)});
  await settled();
  return {states, drawn, connection};
}

test('noVNC that does not load ends the connection, and asks the gateway for nothing', async () => {
  const core = fakeCore();
  const states = [];
  const load = () => Promise.reject(new Error('no such file'));
  connectScreen({core, gateway: 'g1', load, onState: (state) => states.push(state)});
  await settled();
  assert.deepEqual(
    states.map(({kind}) => kind),
    ['lost'],
  );
  assert.deepEqual([core.opened, core.closed], [0, []]);
});

test('a connection draws once it is open, and what is sent stays in order', async () => {
  const core = fakeCore();
  const {states, drawn, connection} = await connected(core);
  assert.equal(drawn.length, 0);
  core.onState({kind: 'open'});
  drawn[0].channel.send(bytes(1));
  drawn[0].channel.send(bytes(2));
  drawn[0].channel.send(bytes(3));
  await settled();
  assert.deepEqual(core.sent, [
    [1, 1],
    [1, 2, 3],
  ]);
  assert.deepEqual(states, [{kind: 'open'}]);
  connection.close();
  await settled();
  assert.equal(drawn[0].gone, true);
  assert.deepEqual(core.closed, [1]);
});

test('a connection that is lost says why once, and one that was closed says nothing', async () => {
  const core = fakeCore();
  const {states, drawn} = await connected(core);
  core.onState({kind: 'open'});
  const lost = {kind: 'lost', problem: {kind: 'network', reason: 'gone'}};
  core.onState(lost);
  drawn[0].onEnd();
  assert.deepEqual(states, [{kind: 'open'}, lost]);

  const other = fakeCore();
  const second = await connected(other);
  second.connection.close();
  other.onState({kind: 'stopped'});
  await settled();
  assert.deepEqual(second.states, []);
  assert.deepEqual(other.closed, [1]);
});

test('a screen that noVNC can’t draw is lost too', async () => {
  const core = fakeCore();
  const {states, drawn} = await connected(core);
  core.onState({kind: 'open'});
  drawn[0].onEnd();
  await settled();
  assert.equal(states.at(-1).kind, 'lost');
  assert.deepEqual(core.closed, [1]);
});

test('a core that refuses to open is lost', async () => {
  const problem = {kind: 'removed'};
  const {states} = await connected({...fakeCore(), open: () => Promise.reject(problem)});
  await settled();
  assert.deepEqual(states, [{kind: 'lost', problem}]);
});

const gatewayWith = (opens, more = {}) => ({
  gateway: 'g1',
  label: 'Work',
  browser: true,
  ports: true,
  complete: true,
  stale: false,
  nodes: Object.entries(opens).map(([name, at]) => ({uid: name, name, title: '', last_remote_open: at})),
  ...more,
});

test('only an open after the first list counts, and the newest one is told', () => {
  const first = model.followOpens(null, [gatewayWith({a: 5, b: 0})]);
  assert.deepEqual(first.fresh, []);
  const same = model.followOpens(first.seen, [gatewayWith({a: 5, b: 0})]);
  assert.deepEqual(same.fresh, []);
  const next = model.followOpens(same.seen, [gatewayWith({a: 6, b: 7})]);
  assert.deepEqual(next.fresh, [{gateway: 'g1', name: 'b', at: 7}]);
  // The gateway forgets the times when it starts again.
  const restarted = model.followOpens(next.seen, [gatewayWith({a: 0, b: 0})]);
  assert.deepEqual(restarted.fresh, []);
  assert.deepEqual(model.followOpens(restarted.seen, [gatewayWith({a: 7, b: 0})]).fresh, []);
});

test('a list that is not complete is no first list', () => {
  const early = model.followOpens(null, [gatewayWith({}, {complete: false})]);
  assert.deepEqual(model.followOpens(early.seen, [gatewayWith({a: 5})]).fresh, []);
});

test('the browser to open is the one of the session in use, else the first there is', () => {
  const gateways = [{gateway: 'g0', browser: false}, gatewayWith({}), gatewayWith({}, {gateway: 'g2'})];
  assert.equal(model.browserGateway(gateways, {gateway: 'g2', uid: 'u'}), 'g2');
  assert.equal(model.browserGateway(gateways, {gateway: 'g0', uid: 'u'}), 'g1');
  assert.equal(model.browserGateway(gateways, null), 'g1');
  assert.equal(model.browserGateway([gateways[0]], null), null);
});

/** Mounts what COMPONENT draws, with the core's commands noted and its channels in the test's hands. */
function mount(answers = {}) {
  const root = installDom('https://devbox.example.com/', 'app');
  const calls = [];
  const channels = [];
  let panes = 0;
  globalThis.screens = [];
  globalThis.window ??= {};
  globalThis.window.__TAURI__ = {
    core: {
      Channel: class {
        constructor() {
          channels.push(this);
        }
      },
      invoke: async (name, args) => {
        calls.push(args?.gateway ? [name, args.gateway] : [name]);
        if (name in answers) return answers[name](args);
        return name === 'browser_open' ? ++panes : null;
      },
    },
  };
  const draw = async (view) => {
    render(view, root);
    await settled();
  };
  const tell = async (state) => {
    channels.at(-1).onmessage(state);
    await settled();
  };
  const count = (name) => calls.filter(([each]) => each === name).length;
  return {root, calls, draw, tell, count};
}

const ACTIONS = {zoomed: false, splitRight() {}, splitDown() {}, zoom() {}, close() {}};
const pane = (more = {}) => html`
  <${BrowserPane}
    gateway=${{id: 'g1', label: 'Work', stale: false}}
    opened=${null}
    onScreen=${true}
    focused=${false}
    actions=${ACTIONS}
    ...${more}
  />
`;
const buttons = (node, out = []) => {
  if (node.localName === 'button') out.push(node);
  for (const child of node.childNodes) buttons(child, out);
  return out;
};
const buttonOf = (root, text) => buttons(root).find((button) => button.textContent.trim() === text);
const press = async (button) => {
  (button.listeners.click ?? button.onclick).call(button, {type: 'click', currentTarget: button, preventDefault() {}});
  await settled();
};

test('hiding the pane keeps its connection, and closing it ends that', async () => {
  const {draw, tell, count} = mount();
  await draw(pane());
  await tell({kind: 'open'});
  await draw(pane({onScreen: false}));
  await draw(pane({onScreen: true}));
  assert.equal(count('browser_open'), 1);
  assert.equal(globalThis.screens.length, 1);
  assert.ok(!globalThis.screens[0].gone);
  await draw(null);
  assert.equal(globalThis.screens[0].gone, true);
  assert.equal(count('browser_close'), 1);
});

test('a pane that was never on screen does not connect yet', async () => {
  const {draw, count} = mount();
  await draw(pane({onScreen: false}));
  assert.equal(count('browser_open'), 0);
  await draw(pane());
  assert.equal(count('browser_open'), 1);
});

test('a browser that does not run is started only when asked', async () => {
  const {root, draw, tell, count, calls} = mount();
  await draw(pane());
  await tell({kind: 'stopped'});
  assert.equal(count('browser_start'), 0);
  assert.equal(buttonOf(root, 'Stop'), undefined);
  await press(buttonOf(root, 'Start the browser'));
  assert.deepEqual(
    calls.filter(([name]) => name !== 'browser_close'),
    [
      ['browser_open', 'g1'],
      ['browser_start', 'g1'],
      ['browser_open', 'g1'],
    ],
  );
});

test('a start that fails says why and can be tried again', async () => {
  const refuse = () => Promise.reject({kind: 'gateway', reason: 'no display'});
  const {root, draw, tell} = mount({browser_start: refuse});
  await draw(pane());
  await tell({kind: 'stopped'});
  await press(buttonOf(root, 'Start the browser'));
  assert.match(root.textContent, /no display/);
  assert.ok(buttonOf(root, 'Start the browser'));
});

test('a lost screen offers to connect again', async () => {
  const {root, draw, tell, count} = mount();
  await draw(pane());
  await tell({kind: 'lost', problem: {kind: 'network', reason: 'refused'}});
  assert.match(root.textContent, /refused/);
  await press(buttonOf(root, 'Reconnect'));
  assert.equal(count('browser_open'), 2);
});

test('a screen that worked and is lost asks the gateway once what became of it', async (t) => {
  let now = 1000;
  t.mock.method(Date, 'now', () => now);
  const {root, draw, tell, count} = mount();
  const lost = {kind: 'lost', problem: {kind: 'network', reason: 'closed'}};
  await draw(pane());
  await tell({kind: 'open'});
  now += 60_000;
  await tell(lost);
  assert.equal(count('browser_open'), 2);
  await tell({kind: 'stopped'});
  assert.ok(buttonOf(root, 'Start the browser'));
});

test('a screen that is lost as soon as it opens is not asked for again and again', async () => {
  const {root, draw, tell, count} = mount();
  await draw(pane());
  await tell({kind: 'open'});
  await tell({kind: 'lost', problem: {kind: 'network', reason: 'closed'}});
  assert.equal(count('browser_open'), 1);
  assert.ok(buttonOf(root, 'Reconnect'));
});

test('Stop stops the browser, and the pane then offers to start it', async () => {
  const {root, draw, tell, count} = mount();
  await draw(pane());
  await tell({kind: 'open'});
  await press(buttonOf(root, 'Stop'));
  assert.equal(count('browser_stop'), 1);
  assert.equal(count('browser_open'), 2);
  await tell({kind: 'stopped'});
  assert.ok(buttonOf(root, 'Start the browser'));
});

test('a page that an agent opens connects a pane that isn’t live, and leaves a live one alone', async () => {
  const {root, draw, tell, count} = mount();
  await draw(pane());
  await tell({kind: 'stopped'});
  const opened = {gateway: 'g1', name: 'api', at: 7};
  await draw(pane({opened}));
  assert.equal(count('browser_open'), 2);
  assert.match(root.textContent, /api opened a page/);
  await tell({kind: 'open'});
  await draw(pane({opened: {...opened, at: 8}}));
  assert.equal(count('browser_open'), 2);
});

test('a pane connects again when its gateway is back', async () => {
  const {draw, tell, count} = mount();
  const gateway = {id: 'g1', label: 'Work', stale: true};
  await draw(pane({gateway}));
  await tell({kind: 'lost', problem: {kind: 'network', reason: 'refused'}});
  assert.equal(count('browser_open'), 1);
  await draw(pane({gateway: {...gateway, stale: false}}));
  assert.equal(count('browser_open'), 2);
});

test('a gateway without a browser says so and offers nothing', async () => {
  const {root, draw, tell} = mount();
  await draw(pane());
  await tell({kind: 'unavailable'});
  assert.match(root.textContent, /Work has no browser/);
  assert.equal(buttonOf(root, 'Start the browser'), undefined);
});

/** The window's part: the hook with a layout that its actions change. */
async function windowWith(answers) {
  const page = mount(answers);
  let layout = layouts.parseLayout(null);
  let browser;
  const failures = [];
  function Page({gateways}) {
    browser = useBrowser({
      gateways,
      layout,
      openPane: (gateway) => (layout = layouts.openBrowser(layout, gateway)),
      onError: (text) => failures.push(text),
    });
    return null;
  }
  const show = (gateways) =>
    page.draw(html`
      <${Page} gateways=${gateways} />
    `);
  return {...page, show, failures, browser: () => browser, layout: () => layout};
}

test('a page that an agent opens asks to be shown, and never opens a pane by itself', async () => {
  const {show, browser, layout} = await windowWith();
  await show([gatewayWith({api: 5})]);
  assert.deepEqual(browser().toasts, []);
  const later = [gatewayWith({api: 6})];
  await show(later);
  assert.deepEqual(
    browser().toasts.map(({gateway, name}) => [gateway, name]),
    [['g1', 'api']],
  );
  assert.equal(layouts.browserPane(layout(), 'g1'), null);
  browser().show('g1');
  await show(later);
  assert.ok(layouts.browserPane(layout(), 'g1'));
  assert.deepEqual(browser().toasts, []);
  assert.equal(browser().opened.get('g1').name, 'api');
});

test('a port opens in the gateway’s browser and then shows it', async () => {
  const {show, browser, layout, calls} = await windowWith();
  await show([gatewayWith({api: 0})]);
  browser().openPort({gateway: 'g1', uid: 'api'}, 5173);
  await settled();
  assert.deepEqual(calls, [['port_open', 'g1']]);
  assert.ok(layouts.browserPane(layout(), 'g1'));
});

test('a port that can’t open says why and shows no pane', async () => {
  const {show, browser, layout, failures} = await windowWith({port_open: () => Promise.reject({kind: 'ended'})});
  await show([gatewayWith({api: 0})]);
  browser().openPort({gateway: 'g1', uid: 'api'}, 5173);
  await settled();
  assert.match(failures.at(-1), /ended/i);
  assert.equal(layouts.browserPane(layout(), 'g1'), null);
});

test('the browser of every tab stays in the page, under the same key', () => {
  const shown = layouts.openBrowser(layouts.parseLayout(null), 'g1');
  const own = (layout) => cellsOf(layout, []).find((cell) => cell.browser);
  assert.ok(own(shown).box);
  const other = layouts.newTab(shown);
  assert.equal(own(other).key, own(shown).key);
  assert.equal(own(other).box, undefined);
  assert.equal(own(other).focused, false);
  const moved = layouts.browserToNewTab(layouts.open(shown, {gateway: 'g1', uid: 'u', title: 'One'}), 'g1');
  assert.equal(own(moved).key, own(shown).key);
});

test('the toast names the session and the gateway, and its buttons say what they do', async () => {
  const {root, draw} = mount();
  const asked = [];
  await draw(html`
    <${BrowserToasts}
      toasts=${[{gateway: 'g1', label: 'Work', name: 'api', at: 7}]}
      onShow=${(gateway) => asked.push(['show', gateway])}
      onDismiss=${(gateway) => asked.push(['dismiss', gateway])}
    />
  `);
  assert.match(root.textContent.replace(/\s+/g, ' '), /api opened a page in the browser of Work/);
  await press(buttonOf(root, 'Show'));
  await press(buttons(root).find((button) => button.attrs['aria-label'] === 'Dismiss'));
  assert.deepEqual(asked, [
    ['show', 'g1'],
    ['dismiss', 'g1'],
  ]);
});
