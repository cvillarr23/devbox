// The graph view's canvas and phone rows, without a DOM: fitting, panning and what a row shows.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui, vendor} from '../_load.mjs';

const {render} = await vendor('preact/render-to-string.module.js');
const {h} = await import('preact');
const {fitScale, startPan, GraphTree} = await ui('session/graph.js');

test("Fit goes below the zoom buttons' minimum when a wide graph needs it, and never above 1", () => {
  const phone = {clientWidth: 390, clientHeight: 700};
  const scale = fitScale(phone, {width: 1414, height: 500});
  assert.ok(scale < 0.4, `scale ${scale}`);
  assert.ok(1414 * scale <= 390 - 24, 'every node fits across');
  assert.equal(fitScale({clientWidth: 2000, clientHeight: 2000}, {width: 400, height: 300}), 1);
});

function fakeCanvas() {
  const listeners = new Map();
  const classes = new Set();
  return {
    scrollLeft: 50,
    scrollTop: 20,
    listeners,
    classes,
    addEventListener: (t, fn) => listeners.set(t, [...(listeners.get(t) || []), fn]),
    removeEventListener: (t, fn) =>
      listeners.set(
        t,
        (listeners.get(t) || []).filter((f) => f !== fn),
      ),
    classList: {add: (c) => classes.add(c), remove: (c) => classes.delete(c)},
    fire(t, e = {}) {
      for (const fn of listeners.get(t) || []) fn(e);
    },
  };
}
const down = {button: 0, clientX: 100, clientY: 100, pointerId: 1, target: {closest: () => null}};
const live = (el) => [...el.listeners.values()].reduce((n, fns) => n + fns.length, 0);

test('a pan follows the pointer and ends on pointerup', () => {
  const el = fakeCanvas();
  startPan(el, down);
  el.fire('pointermove', {clientX: 80, clientY: 90});
  assert.deepEqual([el.scrollLeft, el.scrollTop], [70, 30]);
  el.fire('pointerup');
  assert.equal(live(el), 0);
  assert.ok(!el.classes.has('panning'));
});

test('a pan the browser cancels (a touch gesture it takes over) also ends, and later moves do nothing', () => {
  for (const end of ['pointercancel', 'lostpointercapture']) {
    const el = fakeCanvas();
    startPan(el, down);
    el.fire(end);
    assert.equal(live(el), 0, end);
    assert.ok(!el.classes.has('panning'), end);
    el.fire('pointermove', {clientX: 0, clientY: 0});
    assert.deepEqual([el.scrollLeft, el.scrollTop], [50, 20], end);
  }
});

test('a drag that starts on a node does not pan', () => {
  const el = fakeCanvas();
  startPan(el, {...down, target: {closest: () => ({})}});
  assert.equal(live(el), 0);
});

test('a phone row links each PR that has a URL and shows progress and blockers', () => {
  const session = {
    name: 'api-214',
    title: 'Widget store',
    state: 'working',
    todo: [2, 9],
    blocked: 2,
    prs: [
      {repo: 'acme/api', n: 415, state: 'open', url: 'https://github.com/acme/api/pull/415'},
      {repo: 'acme/web', n: 417, state: 'draft'},
    ],
  };
  const out = render(h(GraphTree, {rows: [{session, depth: 0}], onOpen: () => {}}));
  assert.match(out, /<a class="dx-gtree-pr" href="https:\/\/github.com\/acme\/api\/pull\/415"/);
  assert.equal((out.match(/dx-gtree-pr/g) || []).length, 1, 'a PR without a URL is not a link');
  assert.match(out, />2\/9</);
  assert.match(out, /2 blocked/);
});

test('a phone row opens its session unless the tap is on a real link; an <a> without href does not count', async () => {
  const {unlessLink} = await ui('session/graph.js');
  let opened = 0;
  const tap = unlessLink(() => {
    opened += 1;
  });
  const target = (matches) => ({closest: (sel) => (matches(sel) ? {} : null)});
  tap({target: target((sel) => sel === 'a' || sel === 'a[href]')});
  assert.equal(opened, 0, 'a PR or issue link follows the link');
  tap({target: target((sel) => sel === 'a')});
  assert.equal(opened, 1, 'a Jira key with no URL opens the session');
});

test("a work item's panel names each session's state in text, not only by the coloured dot", async () => {
  const {build} = await ui('session/graph-model.js');
  const {GraphDetail} = await ui('session/graph.js');
  const graph = build([
    {
      name: 'ui-369',
      title: 'Widget',
      state: 'waiting',
      key: 'acme/web#369',
      wi: {kind: 'github', ref: '#369'},
      prs: [],
    },
  ]);
  const out = render(h(GraphDetail, {graph, id: 'w:github:acme/web#369'}));
  assert.match(out, /<span class="dx-sr">needs you: <\/span>/);
});

test('a click selects a node and a second click on it, or Enter, opens it', async () => {
  const {nodeClick} = await ui('session/graph.js');
  const seen = [];
  const n = {id: 's:a'};
  nodeClick(
    n,
    false,
    (id) => seen.push(['select', id]),
    (x) => seen.push(['open', x.id]),
  )();
  nodeClick(
    n,
    true,
    (id) => seen.push(['select', id]),
    (x) => seen.push(['open', x.id]),
  )();
  assert.deepEqual(seen, [
    ['select', 's:a'],
    ['open', 's:a'],
  ]);
});

test('a session node names its level and reason, and a folded PM how much it folds', async () => {
  const {GraphNode} = await ui('session/graph.js');
  const n = {
    id: 's:pm',
    kind: 'session',
    x: 0,
    y: 0,
    w: 184,
    h: 58,
    children: 0,
    folded: 64,
    session: {
      name: 'pm',
      state: 'working',
      attention: {level: 'check', reason: 'stalled', steps: []},
      rollup: {needs: 2, check: 0, unreaped: 1},
    },
  };
  const out = render(h(GraphNode, {n}));
  assert.match(out, /class="dx-gnode session soon pm"/);
  assert.match(
    out,
    /aria-label="Session pm, PM, check soon, no progress, 2 need you · 1 unreaped, 64 sessions folded"/,
  );
});

test("a big lane's fold button names its lane and state, and toggles without selecting a node", async () => {
  const {GraphCanvas} = await ui('session/graph.js');
  const layout = {
    width: 300,
    height: 100,
    edges: [],
    lanes: [{root: 'pm-big', y: 0, h: 100}],
    nodes: [
      {
        id: 's:pm-big',
        kind: 'session',
        x: 0,
        y: 24,
        w: 184,
        h: 58,
        children: 0,
        folded: 70,
        session: {name: 'pm-big', state: 'working'},
      },
    ],
  };
  const fold = {big: new Set(['pm-big']), collapsed: new Set(['pm-big']), onToggle: () => {}};
  const out = render(h(GraphCanvas, {layout, fold}));
  assert.match(out, /<button type="button" class="ln-fold" aria-expanded="false" aria-label="Unfold the pm-big lane"/);
  assert.ok(!/class="ln-fold"[^>]*aria-pressed/.test(out), 'the fold button is not a node');
});

test('a message edge draws its count, an arrow for each direction it was sent and both in its title', async () => {
  const {GraphEdge} = await ui('session/graph.js');
  const e = {
    id: 'msg:a>b',
    from: 'a',
    to: 'b',
    kind: 'msg',
    count: 5,
    forth: 2,
    back: 3,
    label: 'a → b: 2, b → a: 3',
    d: 'M0 0 L1 1',
    at: [40, 12],
  };
  const out = render(h(GraphEdge, {e}));
  assert.match(out, /class="dx-gedge msg"/);
  assert.match(out, /marker-end="url\(#dx-garrow-msg\)"/);
  assert.match(out, /marker-start="url\(#dx-garrow-msg\)"/);
  assert.match(out, /<title>a → b: 2, b → a: 3<\/title>/);
  assert.match(out, /<text class="dx-gcount" x="40" y="12">5<\/text>/);
  assert.ok(!render(h(GraphEdge, {e: {...e, back: 0}})).includes('marker-start'));
});

test('the filters offer a Messages chip with no count until the layer is on, and the legend names its edge', async () => {
  const {GraphFilters, GraphLegend, legendOf} = await ui('session/graph.js');
  const out = render(h(GraphFilters, {kinds: {messages: false}, counts: {}, onKinds: () => {}, onNeedsOnly: () => {}}));
  assert.match(out, /aria-pressed="false">Messages<\/button>/);
  const has = legendOf({nodes: [], edges: [{kind: 'msg'}]});
  assert.equal(has.messages, true);
  assert.match(render(h(GraphLegend, {has})), /messages/);
});
