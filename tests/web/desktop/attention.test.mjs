// The desktop app's notifications and attention marks: the words the core sends, the settings section,
// the clicked notification and which session needs you. The Rust core has its own tests.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import {vendor} from '../ui/_load.mjs';

const at = (path) => new URL(`../../../desktop/app/${path}`, import.meta.url);
const load = (name) => import(at(`ui/${name}`).href);
const {html} = await import('devbox/ui');
const {render} = await vendor('preact/render-to-string.module.js');
const {reasonView, REASONS_BY_LEVEL} = await import('../../../app/web/ui/session/attention-model.js');
const model = await load('settings/notifications-model.js');
const {NotificationsForm} = await load('settings/notifications-section.js');
const {hearOpenRequests} = await load('attention/use-attention.js');
const {findSession} = await load('sidebar/sidebar-model.js');

function coreWords() {
  const source = readFileSync(at('src/attention/words.rs'), 'utf8');
  const table = source.match(/const REASONS[^=]*= &\[(.*?)\n\];/s)[1];
  return Object.fromEntries([...table.matchAll(/\("(\w+)", "([^"]*)"\)/g)].map(([, reason, words]) => [reason, words]));
}

test('a notification says each reason in the dashboard’s words', () => {
  const words = coreWords();
  const reasons = [...REASONS_BY_LEVEL, ['idle', 'idle']];
  assert.deepEqual(Object.keys(words).sort(), reasons.map(([reason]) => reason).sort());
  for (const [reason, level] of reasons) {
    const view = reasonView({reason, level});
    assert.equal(words[reason], view.lead || view.text, reason);
  }
});

test('a time that isn’t one yet leaves the saved one', () => {
  const saved = {quietFrom: '22:00', quietTo: '07:00', muted: []};
  const draft = {quietFrom: '2', quietTo: '', muted: ['g1']};
  assert.deepEqual(model.savable(draft, saved), {quietFrom: '22:00', quietTo: '', muted: ['g1']});
  assert.equal(model.timeError('23:59'), undefined);
  assert.equal(model.timeError(''), undefined);
  for (const text of ['24:00', '7:00', '2']) assert.ok(model.timeError(text), text);
});

test('a gateway is muted once and can be unmuted', () => {
  assert.deepEqual(model.withGateway(['a'], 'b', false), ['a', 'b']);
  assert.deepEqual(model.withGateway(['a', 'b'], 'b', false), ['a', 'b']);
  assert.deepEqual(model.withGateway(['a', 'b'], 'a', true), ['b']);
});

const form = (props) =>
  render(html`
    <${NotificationsForm}
      values=${{quietFrom: '22:00', quietTo: '07:00', muted: ['g2']}}
      gateways=${[
        {id: 'g1', label: 'Work'},
        {id: 'g2', label: 'Lab'},
      ]}
      permission=${{kind: 'granted'}}
      onChange=${() => {}}
      ...${props}
    />
  `);

test('the form has both quiet times and a labelled switch for each gateway', () => {
  const out = form();
  assert.match(out, /value="22:00"/);
  assert.match(out, /value="07:00"/);
  assert.match(out, /for="notify-g1">Notify for Work</);
  const switches = out.match(/<input[^>]*role="switch"[^>]*>/g);
  assert.equal(switches.length, 2);
  assert.match(switches[0], /checked/);
  assert.doesNotMatch(switches[1], /checked/);
  assert.doesNotMatch(out, /role="(status|alert)"/);
});

test('the form says why no notification shows, and what was not saved', () => {
  assert.match(form({permission: {kind: 'denied'}}), /turned off for Devbox Desktop/);
  assert.match(form({permission: {kind: 'unavailable', reason: 'No service.'}}), /can’t be shown\. No service\./);
  assert.match(form({failed: 'disk full'}), /Not saved: disk full/);
  assert.match(form({unreadable: {keys: ['notifications.quiet_from']}}), /Quiet from \(notifications\.quiet_from\)/);
});

test('a clicked notification opens its session until the listener is dropped', async () => {
  const opened = [];
  let handler;
  let stopped = 0;
  const listen = async (name, call) => {
    assert.equal(name, 'open-session');
    handler = call;
    return () => stopped++;
  };
  const stop = hearOpenRequests(listen, (session) => opened.push(session));
  handler({payload: {gateway: 'g', uid: 'u'}});
  await Promise.resolve();
  stop();
  assert.deepEqual(opened, [{gateway: 'g', uid: 'u'}]);
  assert.equal(stopped, 1);
});

test('a listener dropped before it is there is still stopped', async () => {
  let stopped = 0;
  hearOpenRequests(
    async () => () => stopped++,
    () => {},
  )();
  await new Promise((resolve) => setTimeout(resolve));
  assert.equal(stopped, 1);
});

const gatewayWith = (node, stale = false) => [{gateway: 'g', label: 'Work', stale, nodes: [node]}];

test('a session needs you unless its gateway’s news is old', () => {
  const waiting = {uid: 'u', name: 'api', state: 'waiting'};
  const key = {gateway: 'g', uid: 'u'};
  assert.equal(findSession(gatewayWith(waiting), key).needs, true);
  assert.equal(findSession(gatewayWith(waiting, true), key).needs, false);
  assert.equal(findSession(gatewayWith({...waiting, state: 'done'}), key).needs, false);
});

const {focusedSession, panesShown} = await load('layout/view-model.js');
const {parseLayout, open, split, newTab} = await load('layout/layout-model.js');

const onPanes = {starting: false, view: 'panes', settingsSection: null};
const session = (uid) => ({gateway: 'g', uid, title: uid});
const inView = (layout, window = onPanes) => focusedSession(layout, panesShown(window))?.uid ?? null;

test('the session in view is that of the focused pane of the current tab', () => {
  const one = open(parseLayout(null), session('a'));
  const two = split(one, one.tabs[0].focus, 'right', session('b'));
  assert.equal(inView(one), 'a');
  assert.equal(inView(two), 'b');
  assert.equal(inView(newTab(two, session('c'))), 'c');
  assert.equal(inView(newTab(two)), null);
});

test('no session is in view under Settings or the Overview, or before the launch view is picked', () => {
  const layout = open(parseLayout(null), session('a'));
  assert.equal(inView(layout, {...onPanes, settingsSection: 'terminal'}), null);
  assert.equal(inView(layout, {...onPanes, view: 'overview'}), null);
  assert.equal(inView(layout, {...onPanes, starting: true}), null);
  assert.equal(inView(null), null);
});
