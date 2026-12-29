// The graph page's live data: the event stream folded into nodes and laid over /api/sessions entries.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const L = await ui('session/graph-live.js');

test('a snapshot replaces the nodes; a newer patch adds, changes and (with null) removes them', () => {
  let s = L.reduce(null, 'snapshot', {rev: 3, nodes: {a: {name: 'a', state: 'working'}, b: {name: 'b'}}});
  s = L.reduce(s, 'patch', {rev: 4, nodes: {a: {name: 'a', state: 'waiting'}, b: null, c: {name: 'c'}}});
  assert.deepEqual(Object.keys(s.nodes).sort(), ['a', 'c']);
  assert.equal(s.nodes.a.state, 'waiting');
  assert.equal(s.rev, 4);
});

test('a patch at or below the rev already held is stale and changes nothing, nor does one before any snapshot', () => {
  const s = L.reduce(null, 'snapshot', {rev: 5, nodes: {a: {name: 'a', state: 'working'}}});
  assert.equal(L.reduce(s, 'patch', {rev: 5, nodes: {a: {name: 'a', state: 'waiting'}}}), s);
  assert.equal(L.reduce(s, 'patch', {rev: 2, nodes: {a: null}}), s);
  assert.equal(L.reduce(null, 'patch', {rev: 9, nodes: {}}), null);
  assert.equal(L.reduce(s, 'action', {rev: 9}), s);
});

test('the roster changes when a session starts or ends, or a name is reused, and not on a state change', () => {
  const r = L.roster({a: {name: 'a', uid: '1', state: 'working'}});
  assert.equal(L.roster({a: {name: 'a', uid: '1', state: 'waiting'}}), r);
  assert.notEqual(L.roster({a: {name: 'a', uid: '2'}}), r);
  assert.notEqual(L.roster({a: {name: 'a', uid: '1'}, b: {name: 'b', uid: '3'}}), r);
});

test("overlay lays a node's live fields over its entry in the entry's field names, and skips a node of another uid", () => {
  const entry = {
    name: 'a',
    uid: 'u1',
    port: 7700,
    status: 'working',
    pr_list: [],
    work_item_shown: {key: 'acme/web#1'},
  };
  const node = {
    name: 'a',
    uid: 'u1',
    state: 'waiting',
    needs_open: 2,
    todo: {done: 1, total: 3},
    blockers: 1,
    prs: [{ref: 'acme/web#9', lifecycle: 'ready'}],
    work_item: {key: 'acme/web#1', parent: {key: 'acme/web#120'}},
    attention: {level: 'needs', reason: 'pr_ready'},
    rollup: null,
    widget_revs: {board: 4},
    agents: [],
  };
  const out = L.overlay(entry, node);
  assert.equal(out.port, 7700, 'what only /api/sessions has stays');
  assert.deepEqual([out.status, out.needs_open, out.blockers, out.pr_list[0].ref], ['waiting', 2, 1, 'acme/web#9']);
  assert.equal(out.work_item_shown.parent.key, 'acme/web#120');
  assert.equal(out.attention.reason, 'pr_ready');
  const model = {id: 'claude-opus-5-5', via: 'Claude plan'};
  assert.deepEqual(L.overlay({...entry, model: {id: 'old', via: 'Claude plan'}}, {...node, model}).model, model);
  assert.equal(L.overlay({...entry, model}, {...node, model: null}).model, null);
  assert.equal(L.overlay(entry, {...node, uid: 'u2'}), entry);
  assert.equal(L.overlay(entry, undefined), entry);
});

test('subagents, board deps and boards are read from what the stream and the board widget send', () => {
  assert.deepEqual(
    L.subagents({
      agents: [{signals: {subagents: {active: [{id: 'x', type: 'Explore', started: 1}], done: 2}}}, {signals: null}],
    }),
    [{id: 'x', type: 'Explore'}],
  );
  assert.deepEqual(
    L.boardDeps({
      rev: 2,
      items: [
        {kind: 'effort', uid: 'a'},
        {kind: 'dep', uid: 'b', on_uid: 'a'},
        {kind: 'dep', uid: 'c'},
      ],
    }),
    [{from: 'a', to: 'b'}],
  );
  assert.deepEqual(
    [...L.boards([{name: 'wm', widget_revs: {board: 3}}, {name: 'w', widget_revs: {todo: 1}}, {name: 'x'}])],
    [['wm', 3]],
  );
});
