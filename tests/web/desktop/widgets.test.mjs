// The desktop app's widgets panel: the ctx it gives the dashboard's widgets, which session it shows, and the
// note drafts that survive a change of focus. The Rust core lists the allowed routes; it has its own tests.
import assert from 'node:assert/strict';
import test from 'node:test';
import {ui} from '../ui/_load.mjs';
import {installDom} from '../pages/_dom.mjs';

const storage = new Map();
globalThis.window = globalThis;
globalThis.removeEventListener = () => {};
Object.defineProperty(globalThis, 'localStorage', {
  configurable: true,
  value: {
    getItem: (key) => storage.get(key) ?? null,
    setItem: (key, value) => storage.set(key, String(value)),
  },
});

const load = (name) => import(new URL(`../../../desktop/app/ui/${name}`, import.meta.url).href);
const {html} = await ui('base/html.js');
await ui('index.js');
const {options, render} = await import('preact');
const {panelContext, prefsIn} = await load('widgets/host.js');
const {notShown, copyable, panelShown} = await load('widgets/panel-model.js');
const {WidgetPanel} = await load('widgets/panel.js');
const {bundledWidgets} = await load('widgets/scripts.js');

options.requestAnimationFrame = (flush) => setImmediate(flush);
const settled = async () => {
  for (let turn = 0; turn < 12; turn++) await new Promise((resolve) => setImmediate(resolve));
};

const prefs = prefsIn(() => globalThis.localStorage);
const SESSION = {gateway: 'g1', uid: 'u1'};
const node = (more = {}) => ({name: 'api', uid: 'u1', kind: 'claude', children: [], widget_revs: {}, ...more});

/** A core with the notes of one session: {content, version}. CALLS lists the requests. */
function fakeCore(notes = {content: 'first', version: 'v1'}) {
  const calls = [];
  const core = {
    calls,
    notes,
    fail: false,
    copied: [],
    async open() {
      return {panel: 1, widgets: ['05-needs.js', '11-ports.js'], meta: {}, layouts: {}};
    },
    async request(panel, method, path, body) {
      calls.push(`${method} ${path}`);
      if (path !== '/notes') return {status: 200, data: {items: [], events: [], rev: 0}};
      if (core.fail) return {status: 500, data: {error: 'broken'}};
      if (method === 'GET') return {status: 200, data: {...core.notes}};
      if (body.base_version !== core.notes.version) return {status: 409, data: {...core.notes}};
      core.notes = {content: body.content, version: `${core.notes.version}+`};
      return {status: 200, data: {version: core.notes.version}};
    },
    async copy(text) {
      core.copied.push(text);
    },
  };
  return core;
}

const hostOn = (core, nodes = [node()], opened = {panel: 1, meta: {title: 'T'}}) =>
  panelContext({core, session: SESSION, opened, nodes, prefs, focusTerminal: () => {}});

test('the tree comes from the sidebar, with no request', async () => {
  const core = fakeCore();
  const nodes = [node({children: ['kid']}), node({name: 'kid', uid: 'u2'})];
  const {ctx} = hostOn(core, nodes);
  const tree = await ctx.api('/tree?depth=10');
  assert.equal(ctx.session, 'api');
  assert.deepEqual(Object.keys(tree.data.nodes), ['api', 'kid']);
  assert.deepEqual(core.calls, []);
});

test('a widget is told of its revision at once and when it moves, and no more after it stops', () => {
  const host = hostOn(fakeCore(), [node({widget_revs: {needs: 1}})]);
  const seen = [];
  const stop = host.ctx.watchWidget('needs', (rev) => seen.push(rev));
  host.update([node({widget_revs: {needs: 1, todo: 5}})]);
  host.update([node({widget_revs: {needs: 2}})]);
  stop();
  host.update([node({widget_revs: {needs: 3}})]);
  assert.deepEqual(seen, [1, 2]);
});

test('the notes are read again only when their revision moves', async () => {
  const core = fakeCore();
  const host = hostOn(core, [node({widget_revs: {notes: 'v1'}})]);
  await host.ctx.api('/notes');
  await host.ctx.api('/notes');
  assert.deepEqual(core.calls, ['GET /notes']);
  core.notes = {content: 'theirs', version: 'v2'};
  host.update([node({widget_revs: {notes: 'v2'}})]);
  assert.equal((await host.ctx.api('/notes')).data.content, 'theirs');
  assert.equal(core.calls.length, 2);
});

test('a read of the notes that started before a save is not kept', async () => {
  const core = fakeCore();
  const answer = core.request;
  let release;
  const held = new Promise((resolve) => (release = resolve));
  core.request = async (panel, method, path, body) => {
    if (method !== 'GET') return answer(panel, method, path, body);
    const early = await answer(panel, method, path, body);
    await held;
    return early;
  };
  const host = hostOn(core, [node({widget_revs: {notes: 'v1'}})]);
  const early = host.ctx.api('/notes');
  await host.ctx.api('/notes', {method: 'PUT', body: {content: 'mine', base_version: 'v1'}});
  release();
  await early;
  assert.equal((await host.ctx.api('/notes')).data.content, 'mine');
});

test('a request that does not reach the gateway rejects, as fetch does', async () => {
  const core = fakeCore();
  core.request = () => Promise.reject({kind: 'network', reason: 'offline'});
  await assert.rejects(hostOn(core).ctx.api('/widgets/needs'), /offline/);
});

test('a read of the meta that a newer one overtook changes nothing', async () => {
  const answers = [];
  const core = {request: () => new Promise((resolve) => answers.push(resolve))};
  const {ctx} = hostOn(core);
  const titles = [];
  ctx.onMetaChange((meta) => titles.push(meta.title));
  const older = ctx.refreshMeta();
  const newer = ctx.refreshMeta();
  answers[1]({status: 200, data: {title: 'new'}});
  answers[0]({status: 200, data: {title: 'old'}});
  assert.equal((await older).fresh, false);
  await newer;
  assert.deepEqual(titles, ['new']);
  assert.equal(ctx.meta.title, 'new');
});

test('the widgets the app has no copy of are named, and only web addresses are copied', () => {
  assert.deepEqual(notShown(['05-needs.js', '11-ports.js', 'mine.js']), ['ports', 'mine']);
  assert.equal(copyable('https://example.com/a'), 'https://example.com/a');
  for (const href of ['javascript:alert(1)', '/s/x', '#top', '', null]) assert.equal(copyable(href), null);
});

const panel = (root, core, {info, folded = false}) =>
  render(
    html`
      <${WidgetPanel}
        core=${core}
        info=${info}
        nodes=${info ? [info.node] : []}
        folded=${folded}
        onFold=${() => {}}
        focusTerminal=${() => {}}
      />
    `,
    root,
  );

const info = (uid, more = {}) => ({gateway: 'g1', node: node({uid, name: `s-${uid}`, ...more})});

test('a folded panel asks nothing, and shows what waits', async () => {
  const root = installDom('https://devbox.example.com/', 'app');
  const core = fakeCore();
  let opens = 0;
  core.open = () => ++opens;
  panel(root, core, {info: info('u1', {needs_open: 3}), folded: true});
  await settled();
  assert.equal(opens, 0);
  assert.deepEqual(core.calls, []);
  assert.match(root.textContent, /3/);
  render(null, root);
});

test('the panel is beside the panes only, and not while Settings is over them', () => {
  const open = {showingPanes: true, settingsSection: null, settings: {show: true}};
  assert.equal(panelShown(open), true);
  assert.equal(panelShown({...open, showingPanes: false}), false);
  assert.equal(panelShown({...open, settingsSection: 'general'}), false);
  assert.equal(panelShown({...open, settings: {show: false}}), false);
  assert.equal(panelShown({...open, settings: null}), false);
});

test('a pane without a session keeps the panel and says so', async () => {
  const root = installDom('https://devbox.example.com/', 'app');
  panel(root, fakeCore(), {info: null});
  await settled();
  assert.match(root.textContent, /No session in this pane\./);
  render(null, root);
});

test('an answer for the session that lost the focus is not shown on the next one', async () => {
  const root = installDom('https://devbox.example.com/', 'app');
  await bundledWidgets();
  const core = fakeCore();
  const waiting = new Map();
  core.open = ({uid}) => new Promise((resolve) => waiting.set(uid, resolve));
  const opened = (name) => ({panel: 1, widgets: [`99-${name}.js`], meta: {}, layouts: {}});
  panel(root, core, {info: info('u1')});
  await settled();
  panel(root, core, {info: info('u2')});
  await settled();
  waiting.get('u2')(opened('yankee'));
  await settled();
  waiting.get('u1')(opened('zulu'));
  await settled();
  assert.match(root.textContent, /yankee/);
  assert.doesNotMatch(root.textContent, /zulu/);
  render(null, root);
});

/** Gives ELEMENT the event NAME, under the spelling Preact registered it with in this DOM. */
async function fire(element, name) {
  const type = Object.keys(element.listeners).find((each) => each.toLowerCase() === name);
  element.listeners[type].call(element, {type, target: element, currentTarget: element, preventDefault() {}});
  await settled();
}

// The dashboard's notes widget, as the panel mounts it.
const notesWidget = (await bundledWidgets()).find((widget) => widget.id === 'notes');

/** Mounts the notes widget in edit mode on a host of its own, as after a change of focus. */
async function mountNotes(core, scope = true) {
  const root = installDom('https://devbox.example.com/', 'app');
  prefs.set('notesMode', 'edit');
  const {ctx} = hostOn(core);
  const own = scope ? ctx : Object.create(ctx, {scope: {value: undefined}});
  own.poll = () => () => {};
  render(
    html`
      <${notesWidget.component} ctx=${own} />
    `,
    root,
  );
  await settled();
  const box = () => root.all((element) => element.localName === 'textarea')[0];
  return {
    root,
    box,
    text: () => box().value ?? box().getAttribute('value'),
    async type(text) {
      box().value = text;
      await fire(box(), 'input');
    },
    async press(label) {
      const button = root.all((element) => element.localName === 'button' && element.textContent === label)[0];
      await fire(button, 'click');
    },
    async leave() {
      render(null, root);
      await settled();
    },
  };
}

const draft = () => prefs.get('notesDraft.g1/u1', null);

test('a note that could not be saved is still there after a change of focus', async () => {
  storage.clear();
  const core = fakeCore();
  const notes = await mountNotes(core);
  core.fail = true;
  await notes.type('typed');
  await notes.leave();
  assert.equal(draft().text, 'typed');

  core.fail = false;
  const again = await mountNotes(core);
  assert.equal(again.text(), 'typed');
  await again.leave();
  assert.equal(core.notes.content, 'typed');
  assert.equal(draft(), null);
});

test('a saved note leaves no draft to come back over newer text', async () => {
  storage.clear();
  const core = fakeCore();
  const notes = await mountNotes(core);
  await notes.type('typed');
  await notes.leave();
  assert.equal(draft(), null);

  core.notes = {content: 'newer, by an agent', version: 'v9'};
  const again = await mountNotes(core);
  assert.equal(again.text(), 'newer, by an agent');
  await again.leave();
});

test('a stale save shows the newer text and loses nothing typed, until the user drops it', async () => {
  storage.clear();
  const core = fakeCore();
  const notes = await mountNotes(core);
  await notes.type('typed');
  core.notes = {content: 'newer, by an agent', version: 'v9'};
  await notes.leave();

  const again = await mountNotes(core);
  assert.equal(again.text(), 'typed');
  assert.match(again.root.textContent, /newer, by an agent/);
  assert.equal(core.notes.content, 'newer, by an agent');
  const theirs = again.root.all(
    (element) => element.localName === 'button' && /theirs|newer/i.test(element.textContent),
  );
  await again.press(theirs[0].textContent);
  assert.equal(draft(), null);
  assert.equal(again.text(), 'newer, by an agent');
  await again.leave();
});

test('a save that was already on its way is not a conflict', async () => {
  storage.clear();
  const core = fakeCore({content: 'typed', version: 'v2'});
  prefs.set('notesDraft.g1/u1', {text: 'typed and more', version: 'v1'});
  core.request = async (panelId, method) =>
    method === 'GET'
      ? {status: 200, data: {content: 'typed', version: 'v2'}}
      : {status: 409, data: {content: 'typed and more', version: 'v3'}};
  const notes = await mountNotes(core);
  await notes.press('Keep mine');
  assert.equal(draft(), null);
  await notes.leave();
});

test('the dashboard, which has no scope, keeps no drafts', async () => {
  storage.clear();
  const core = fakeCore();
  const notes = await mountNotes(core, false);
  core.fail = true;
  await notes.type('typed');
  await notes.leave();
  assert.equal(
    [...storage.keys()].some((key) => key.includes('notesDraft')),
    false,
  );
});
