// The desktop app's toasts for the links that agents open, and which sessions the page reports as shown.
// The Rust core claims, checks and opens the links; it has its own tests.
import assert from 'node:assert/strict';
import test from 'node:test';
import {ui, vendor} from '../ui/_load.mjs';
import {installDom} from '../pages/_dom.mjs';

const load = (name) => import(new URL(`../../../desktop/app/ui/${name}`, import.meta.url).href);
const {html} = await ui('base/html.js');
const {options, render} = await import('preact');
const {render: toText} = await vendor('preact/render-to-string.module.js');
const model = await load('links/links-model.js');
const {LinkToasts} = await load('links/link-toasts.js');
const {useLinks} = await load('links/use-links.js');
const layouts = await load('layout/layout-model.js');
const {GeneralSection} = await load('settings/general-section.js');

options.requestAnimationFrame = (flush) => setImmediate(flush);
const settled = async () => {
  for (let turn = 0; turn < 6; turn++) await new Promise((resolve) => setImmediate(resolve));
};

const URL_SHOWN = 'https://example.com/a?b=c';
const note = (outcome, more = {}) => ({
  gateway: 'g1',
  uid: 'u1',
  session: 'Fix the login',
  id: 'l1',
  url: URL_SHOWN,
  outcome,
  ...more,
});
const opened = note({kind: 'opened'});
const failed = note({kind: 'failed', reason: 'no browser'});
const refused = note({kind: 'refused'}, {url: 'javascript:alert(1)'});

const drawn = (...notes) =>
  toText(html`
    <${LinkToasts}
      toasts=${notes.reduce(model.withNote, [])}
      onOpen=${() => {}}
      onCopy=${() => {}}
      onDismiss=${() => {}}
    />
  `);

test('a toast says what was opened, for which session, and offers to copy it', () => {
  const out = drawn(opened);
  assert.match(out, /role="status"/);
  assert.match(out, /Opened/);
  assert.match(out, /Fix the login/);
  assert.match(out, /https:\/\/example\.com\/a\?b=c/);
  assert.match(out, />Copy</);
  assert.doesNotMatch(out, />Open</);
  assert.doesNotMatch(out, /<a /);
});

test('only a link that failed offers to open it again', () => {
  const out = drawn(failed);
  assert.match(out, /no browser/);
  assert.match(out, />Open</);
  assert.doesNotMatch(drawn(refused), />Open</);
  assert.match(drawn(refused), /javascript:alert\(1\)/);
});

test('a link has one toast, and only the newest toasts stay', () => {
  const again = model.withNote(model.withNote([], failed), opened);
  assert.deepEqual(
    again.map((toast) => toast.note.outcome.kind),
    ['opened'],
  );
  const many = Array.from({length: 9}, (_, at) => note({kind: 'opened'}, {id: `l${at}`}));
  const kept = many.reduce(model.withNote, []);
  assert.equal(kept.length, model.MOST_TOASTS);
  assert.equal(kept.at(-1).note.id, 'l8');
});

test('the same id on two gateways is two links', () => {
  assert.equal([opened, {...opened, gateway: 'g2'}].reduce(model.withNote, []).length, 2);
});

test('the sessions in a pane of any tab count as shown', () => {
  const session = (uid) => ({gateway: 'g1', uid, title: uid});
  let layout = layouts.open(layouts.parseLayout(null), session('u1'));
  layout = layouts.newTab(layout, session('u2'));
  assert.deepEqual(model.shownSessions(layout), [
    {gateway: 'g1', uid: 'u1'},
    {gateway: 'g1', uid: 'u2'},
  ]);
});

/** A page with the hook, and a core that answers as ANSWERS say. */
async function page(answers = {}) {
  const root = installDom('https://devbox.example.com/', 'app');
  const calls = [];
  let hear;
  globalThis.window ??= {};
  globalThis.window.__TAURI__ = {
    core: {
      invoke: async (name, args) => {
        calls.push([name, args]);
        return answers[name]?.(args);
      },
    },
    event: {
      listen: async (name, handler) => {
        hear = (payload) => handler({payload});
        return () => {};
      },
    },
  };
  let links;
  function Page({layout}) {
    links = useLinks(layout);
    return html`
      <${LinkToasts} ...${links} />
    `;
  }
  const draw = async (layout) => {
    render(
      html`
        <${Page} layout=${layout} />
      `,
      root,
    );
    await settled();
  };
  await draw(null);
  return {root, calls, draw, hear: async (each) => (hear(each), settled()), links: () => links};
}

test('the page reports its sessions once they are known and when they change', async () => {
  const {calls, draw} = await page();
  assert.deepEqual(calls, []);
  const layout = layouts.open(layouts.parseLayout(null), {gateway: 'g1', uid: 'u1', title: 'One'});
  await draw(layout);
  await draw({...layout});
  assert.deepEqual(calls, [['links_shown', {sessions: [{gateway: 'g1', uid: 'u1'}]}]]);
});

test('opening again names the link by its id and shows what became of it', async () => {
  const {calls, hear, links} = await page({link_open: () => opened});
  await hear(failed);
  links().onOpen(links().toasts[0]);
  await settled();
  assert.deepEqual(calls.at(-1), ['link_open', {session: {gateway: 'g1', uid: 'u1'}, id: 'l1'}]);
  assert.equal(links().toasts[0].note.outcome.kind, 'opened');
});

test('a link that another viewer has now says so and can be tried again', async () => {
  const {hear, links} = await page({link_open: () => null});
  await hear(failed);
  links().onOpen(links().toasts[0]);
  await settled();
  const [toast] = links().toasts;
  assert.equal(toast.problem, model.ELSEWHERE);
  assert.equal(toast.busy, false);
});

test('a request that fails says why', async () => {
  const {hear, links} = await page({link_open: () => Promise.reject({kind: 'network', reason: 'refused'})});
  await hear(failed);
  links().onOpen(links().toasts[0]);
  await settled();
  assert.match(links().toasts[0].problem, /refused|reach/i);
});

test('Copy copies the address and says so', async () => {
  const {calls, hear, links} = await page();
  await hear(opened);
  links().onCopy(links().toasts[0]);
  await settled();
  assert.deepEqual(calls.at(-1), ['clipboard_write', {text: URL_SHOWN}]);
  assert.equal(links().toasts[0].copied, true);
});

test('General has the setting for whose links are opened', () => {
  const out = toText(html`
    <${GeneralSection} />
  `);
  assert.match(out, /for="general-links"/);
  assert.match(out, /Sessions in a pane/);
  assert.match(out, /All sessions/);
  assert.match(out, /No sessions/);
});

test('only a toast for a link that opened goes away by itself', () => {
  const brief = (one, change = {}) => model.isBrief({...model.withNote([], one)[0], ...change});
  assert.equal(brief(opened), true);
  assert.equal(brief(opened, {problem: 'Not copied'}), false);
  assert.equal(brief(failed), false);
  assert.equal(brief(refused), false);
});
