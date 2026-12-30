// The desktop app's Overview: what is a project, what is another session, and the order that stays put.
// The page's DOM and the Rust core have their own tests.
import assert from 'node:assert/strict';
import test from 'node:test';
import {vendor} from '../ui/_load.mjs';

const load = (name) => import(new URL(`../../../desktop/app/ui/overview/${name}`, import.meta.url).href);
const model = await load('overview-model.js');

const node = (name, changes) => ({name, uid: `uid-${name}`, children: [], kind: '', parent: '', ...changes});
const at = (level, since, changes) => ({level, since, reason: 'working', steps: [], ...changes});
const gateway = (nodes, changes) => ({
  gateway: 'g1',
  label: 'Work',
  stale: false,
  lastSeen: null,
  complete: true,
  nodes,
  ...changes,
});
const names = (cards) => cards.map((card) => card.node.name);
const build = (gateways, memory = new Map(), now = 1000000) => model.overviewOf(gateways, memory, now);

test('a project is a top-level session with children; shells are never cards', () => {
  const nodes = [
    node('pm', {children: ['kid', 'scratch', 'grandkid']}),
    node('kid', {parent: 'pm', children: ['grandkid']}),
    node('grandkid', {parent: 'kid'}),
    node('scratch', {parent: 'pm', kind: 'shell'}),
    node('solo'),
    node('loose-shell', {kind: 'shell'}),
  ];
  const {projects, others} = build([gateway(nodes)]);
  assert.deepEqual(names(projects), ['pm']);
  assert.deepEqual(names(others), ['solo']);
});

test('a detached session and one whose parent is gone are top-level', () => {
  const nodes = [
    node('detached'),
    node('left', {parent: 'ended', parent_gone: true}),
    node('unlisted', {parent: 'nobody'}),
    node('pm', {children: ['kid']}),
    node('kid', {parent: 'pm'}),
  ];
  const {projects, others} = build([gateway(nodes)]);
  assert.deepEqual(names(projects), ['pm']);
  assert.deepEqual(names(others).sort(), ['detached', 'left', 'unlisted']);
});

test('two gateways with the same session name stay two cards, each with its gateway', () => {
  const cards = build([
    gateway([node('api')], {gateway: 'g1', label: 'Work'}),
    gateway([node('api')], {gateway: 'g2', label: 'Home'}),
  ]).others;
  assert.equal(cards.length, 2);
  assert.deepEqual(new Set(cards.map((card) => card.key)), new Set(['g1/uid-api', 'g2/uid-api']));
  assert.deepEqual(new Set(cards.map((card) => card.gatewayLabel)), new Set(['Work', 'Home']));
});

test('a project card carries its rollup, work item and steps as session-card props', () => {
  const attention = at('needs', 10, {
    reason: 'pr_ready',
    workflow: 'pm',
    steps: [
      {id: 'children', state: 'done', n: 2, of: 2},
      {id: 'merged', state: 'now', n: 1, of: 2},
    ],
  });
  const pm = node('pm', {
    title: 'Ship the thing',
    children: ['kid'],
    attention,
    rollup: {needs: 2, check: 1, unreaped: 1},
    work_item: {provider: 'github', key: 'acme/web#12', url: 'https://github.com/acme/web/issues/12'},
  });
  const kid = node('kid', {parent: 'pm'});
  const [card] = build([gateway([pm, kid])], new Map(), 1000000).projects;
  assert.deepEqual(card.rollup, {needs: 2, check: 1, unreaped: 1});
  assert.equal(card.session.title, 'Ship the thing');
  assert.equal(card.session.attention, attention);
  assert.deepEqual(card.session.wi, {kind: 'github', ref: '#12', url: undefined});
  assert.equal(card.session.now, 1000000);
});

test('a PR on a card has no address, since the app opens no links yet', () => {
  const solo = node('solo', {
    prs: [{ref: 'acme/web#3', url: 'https://github.com/acme/web/pull/3', lifecycle: 'ready', checks: 'SUCCESS'}],
  });
  const [card] = build([gateway([solo])]).others;
  assert.equal(card.session.prs[0].url, undefined);
  assert.equal(card.session.prs[0].checks, 'pass');
});

test('a project sorts by the worst level in its subtree, then oldest, then name', () => {
  const nodes = [
    node('calm', {children: ['calm-kid'], attention: at('ontrack', 1)}),
    node('calm-kid', {parent: 'calm', attention: at('ontrack', 1)}),
    node('urgent', {children: ['urgent-kid'], attention: at('ontrack', 2)}),
    node('urgent-kid', {parent: 'urgent', attention: at('needs', 30)}),
    node('older', {children: ['older-kid'], attention: at('check', 5)}),
    node('older-kid', {parent: 'older', attention: at('check', 5)}),
  ];
  assert.deepEqual(names(build([gateway(nodes)]).projects), ['urgent', 'older', 'calm']);
});

test('a card moves when its level changes, and not when its reason does', () => {
  const first = [node('a', {attention: at('needs', 10)}), node('b', {attention: at('needs', 20)})];
  const one = build([gateway(first)]);
  assert.deepEqual(names(one.others), ['a', 'b']);
  const later = [
    node('a', {attention: at('needs', 99, {reason: 'ci_red'}), last_activity_at: 99}),
    node('b', {attention: at('needs', 20), last_activity_at: 100}),
  ];
  const kept = build([gateway(later)], one.memory);
  assert.deepEqual(names(kept.others), ['a', 'b']);
  const moved = [node('a', {attention: at('check', 99)}), later[1]];
  assert.deepEqual(names(build([gateway(moved)], kept.memory).others), ['b', 'a']);
});

test('a gateway going offline keeps its cards in place and marks them stale', () => {
  const nodes = [node('a', {attention: at('needs', 10)}), node('b', {attention: at('needs', 20)})];
  const live = build([gateway(nodes)]);
  const stale = build([gateway(nodes, {stale: true, lastSeen: 900})], live.memory);
  assert.deepEqual(names(stale.others), ['a', 'b']);
  assert.equal(stale.others[0].stale, true);
  assert.equal(stale.others[0].lastSeen, 900);
});

const {html} = await import('devbox/ui');
const {render} = await vendor('preact/render-to-string.module.js');
const overviewPage = await load('overview-page.js');
const {OverviewPage} = overviewPage;
const {OverviewRow} = await load('overview-row.js');

const page = (gateways, onOpen = () => {}, onAdd = () => {}) =>
  render(html`
    <${OverviewPage} gateways=${gateways} onOpen=${onOpen} onAdd=${onAdd} />
  `);

test('the page keeps a card’s place through an unmount when the window owns its memory', () => {
  const memory = {current: new Map()};
  const show = (nodes) =>
    render(html`
      <${OverviewPage} gateways=${[gateway(nodes)]} memory=${memory} onOpen=${() => {}} onAdd=${() => {}} />
    `);
  const first = [node('a', {attention: at('needs', 10)}), node('b', {attention: at('needs', 20)})];
  assert.ok(show(first).indexOf('data-key="g1/uid-a"') < show(first).indexOf('data-key="g1/uid-b"'));
  const later = [node('a', {attention: at('needs', 99, {reason: 'ci_red'})}), node('b', {attention: at('needs', 20)})];
  const out = show(later);
  assert.ok(out.indexOf('data-key="g1/uid-a"') < out.indexOf('data-key="g1/uid-b"'));
});

test('a click on a nested control stays inside the card', () => {
  const tile = {closest: (selector) => (selector.includes('[tabindex]') ? tile : null)};
  const tip = {closest: (selector) => (selector.includes('[tabindex]') ? tip : null)};
  const link = {closest: (selector) => (selector.includes('a[href]') ? link : null)};
  const child = {closest: () => tile};
  const from = (target) => overviewPage.fromNestedControl({target, currentTarget: tile});
  assert.equal(from(tile), false);
  assert.equal(from(child), false);
  assert.equal(from(tip), true);
  assert.equal(from(link), true);
});

test('the page shows projects and other sessions with their gateways and offline time', () => {
  const pm = node('pm', {
    title: 'Ship it',
    children: ['kid'],
    attention: at('needs', 10),
    rollup: {needs: 1, check: 0, unreaped: 0},
  });
  const kid = node('kid', {parent: 'pm', attention: at('needs', 10)});
  const solo = node('solo', {title: 'Loose end', attention: at('idle', 20)});
  const out = page([
    gateway([pm, kid, solo], {gateway: 'g1', label: 'Work'}),
    gateway([node('home', {attention: at('idle', 30)})], {
      gateway: 'g2',
      label: 'Home',
      stale: true,
      lastSeen: 1766000000,
    }),
  ]);
  assert.match(out, /Projects/);
  assert.match(out, /Other sessions/);
  assert.match(out, /Ship it/);
  assert.match(out, /Loose end/);
  assert.match(out, /Work/);
  assert.match(out, /Home/);
  assert.match(out, /1 needs you/);
  assert.match(out, /Offline · last seen/);
  assert.match(out, /role="link"/);
  assert.match(out, /tabindex="0"/);
  assert.match(out, /g1\/uid-pm/);
});

test('the page offers to add a gateway, and says when there are no sessions', () => {
  assert.match(page([]), /Add your first gateway/);
  assert.match(page([gateway([])]), /No sessions yet/);
  assert.match(page(null), /aria-label="Loading"/);
});

test('the Overview row is current only while the Overview is shown', () => {
  const row = (current) =>
    render(html`
      <${OverviewRow} current=${current} onClick=${() => {}} />
    `);
  assert.match(row(true), /Overview/);
  assert.match(row(true), /aria-current="true"/);
  assert.doesNotMatch(row(false), /aria-current/);
});

const startup = await load('startup-model.js');
const choice = (changes) => startup.startupChoice({openOn: 'last-session', last: null, gateways: [], ...changes});

test('startup waits for the settings and the first session snapshot', () => {
  assert.equal(choice({openOn: null}), 'wait');
  assert.equal(choice({gateways: null, last: {gateway: 'g1', uid: 'u'}}), 'wait');
});

test('startup opens the Overview by default, or with no saved session', () => {
  assert.equal(choice({openOn: 'overview'}), 'overview');
  assert.equal(choice({last: null}), 'overview');
});

test('startup opens the saved session when its gateway has it, even offline', () => {
  const last = {gateway: 'g1', uid: 'uid-a'};
  assert.equal(choice({last, gateways: [gateway([node('a')])]}), 'session');
  assert.equal(choice({last, gateways: [gateway([node('a')], {stale: true})]}), 'session');
  assert.equal(choice({last, gateways: [gateway([node('a')], {gateway: 'g2'})]}), 'overview');
});

test('startup opens the Overview when the session ended, but waits while the list is incomplete', () => {
  const last = {gateway: 'g1', uid: 'uid-gone'};
  assert.equal(choice({last, gateways: [gateway([node('a')], {complete: false})]}), 'wait');
  assert.equal(choice({last, gateways: [gateway([node('a')], {complete: true})]}), 'overview');
  assert.equal(choice({last, gateways: [gateway([node('a')], {complete: false, stale: true})]}), 'overview');
  assert.equal(choice({last, gateways: [gateway([node('a')], {gateway: 'g2'})]}), 'overview');
});
