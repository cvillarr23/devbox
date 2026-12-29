import {test} from 'node:test';
import assert from 'node:assert/strict';
import * as N from '../../../../app/web/ui/widgets/needs/needs-model.js';

const item = (session, id, extra = {}) => ({session, id, v: 1, text: id, kind: 'do', state: 'open', ...extra});

test('open items sharing a key are one row, in list order, closed items left out', () => {
  const rows = N.rows([
    item('core', 'n1', {key: 'bao:espn'}),
    item('ui', 'n1'),
    item('ui', 'n2', {key: 'bao:espn'}),
    item('ui', 'n3', {state: 'done'}),
  ]);
  assert.deepEqual(
    rows.map((r) => [r.id, r.items.length, r.sessions]),
    [
      ['core/n1', 2, ['core', 'ui']],
      ['ui/n1', 1, ['ui']],
    ],
  );
});

test('a single session read is tagged with that session', () => {
  const [row] = N.rows([{id: 'n1', text: 'a', state: 'open'}], 'worker');
  assert.equal(row.items[0].session, 'worker');
  assert.equal(row.kind, 'do');
});

test('decide rows come apart from do and check', () => {
  const {decide, work} = N.sections(
    N.rows([item('a', 'n1', {kind: 'decide'}), item('a', 'n2', {kind: 'check'}), item('a', 'n3')]),
  );
  assert.deepEqual(
    decide.map((r) => r.id),
    ['a/n1'],
  );
  assert.deepEqual(
    work.map((r) => r.id),
    ['a/n2', 'a/n3'],
  );
});

test('a tick sets the state of every item in the row, by owning session, without base_v', () => {
  const [row] = N.rows([item('core', 'n1', {key: 'k'}), item('ui', 'n4', {key: 'k'})]);
  assert.deepEqual(N.stateOps(row.items, 'done'), {
    core: [{op: 'update', id: 'n1', fields: {state: 'done'}}],
    ui: [{op: 'update', id: 'n4', fields: {state: 'done'}}],
  });
});

test('merging gives both rows one key, every member checked against the version the panel saw', () => {
  const [a, b] = N.rows([item('core', 'n1', {v: 3}), item('ui', 'n2', {key: 'bao:x'})]);
  assert.deepEqual(N.mergeOps(a, b), {
    key: 'bao:x',
    ops: {
      core: [{op: 'update', id: 'n1', base_v: 3, fields: {key: 'bao:x'}}],
      ui: [{op: 'update', id: 'n2', base_v: 1, fields: {key: 'bao:x'}}],
    },
  });
  const [c, d] = N.rows([item('core', 'n1'), item('ui', 'n2')]);
  assert.equal(N.mergeOps(c, d).key, 'merge:core/n1');
});

test('sessions named like Object properties group safely', () => {
  const ops = N.stateOps([item('constructor', 'n1'), item('__proto__', 'n2'), item('toString', 'n3')], 'done');
  assert.deepEqual(Object.keys(ops).sort(), ['__proto__', 'constructor', 'toString']);
  assert.equal(ops.constructor[0].id, 'n1');
});

test('moves go by displayed rows, a keyed row moving with all its members', () => {
  const items = [
    item('s', 'a', {key: 'k'}),
    item('s', 'x', {state: 'done'}),
    item('s', 'b', {key: 'k'}),
    item('s', 'c'),
    item('s', 'd'),
  ];
  const list = N.rows(items); // [a+b], c, d
  assert.deepEqual(N.moveOps(items, list, 1, -1), [{op: 'move', id: 'c', before: 'a'}]);
  assert.deepEqual(N.moveOps(items, list, 0, 1), [
    {op: 'move', id: 'a', before: 'd'},
    {op: 'move', id: 'b', before: 'd'},
  ]);
  assert.deepEqual(N.moveOps(items, list, 1, 1), [{op: 'move', id: 'c'}]);
  assert.deepEqual(N.moveOps(items, list, 0, -1), []);
  assert.deepEqual(N.moveOps(items, list, 2, 1), []);
});

test('closed items newest first, all of them unless limited', () => {
  const many = Array.from({length: 25}, (_, i) => item('s', 'n' + i, {state: 'done', done_at: i}));
  assert.equal(N.closed(many).length, 25);
  assert.equal(N.closed(many, null, 3).length, 3);
  const out = N.closed([
    item('s', 'n1', {state: 'done', done_at: 5}),
    item('s', 'n2', {state: 'dismissed', done_at: 9}),
    item('s', 'n3'),
  ]);
  assert.deepEqual(
    out.map((i) => i.id),
    ['n2', 'n1'],
  );
});

test("a keyed row shows each member's distinct link and command, and who added them", () => {
  const [row] = N.rows([
    item('a', 'n1', {key: 'k', link: 'https://x.test/1', command: 'make a'}),
    item('b', 'n1', {
      key: 'k',
      link: 'https://x.test/2',
      command: 'make a',
      added_by: {session: 'user'},
      created_at: 100,
    }),
  ]);
  const facts = N.rowFacts(row, {now: 160});
  assert.deepEqual(facts.links, ['https://x.test/1', 'https://x.test/2']);
  assert.deepEqual(facts.commands, ['make a']);
  assert.deepEqual(facts.who, ['agent', 'you']);
  assert.equal(N.rowFacts(row, {source: true}).key, 'k');
  assert.deepEqual(N.rowFacts(row, {source: true}).sessions, ['a', 'b']);
  assert.equal(N.rowFacts({...row, items: [{...row.items[0], link: 'javascript:alert(1)'}]}).links.length, 0);
});

test('a closed row shows when it was closed, and ages read as the rail shows them', () => {
  const [row] = [N.closedRow(item('s', 'n1', {state: 'done', done_at: 100, created_at: 0}))];
  assert.equal(N.rowFacts(row, {now: 100 + 7200}).when, '2h');
  assert.equal(N.ago(100, 130), 'just now');
  assert.equal(N.ago(undefined, 130), '');
});

test('a write that cannot reach devbox is a failure result, not a rejection', async () => {
  const failed = await N.apply({s: [{op: 'update', id: 'n1', fields: {state: 'done'}}]}, async () => {
    throw new Error('offline');
  });
  assert.equal(failed.status, 0);
  assert.match(failed.data.error, /offline/);
  assert.equal(await N.apply({s: []}, async () => ({ok: true})), null);
});

test('tree counts and revs cover the root and every descendant once', () => {
  const nodes = {
    pm: {needs_open: 1, children: ['a', 'b', 'sh'], widget_revs: {needs: 2}},
    a: {needs_open: 2, children: ['a1']},
    a1: {needs_open: 3, children: ['a']},
    b: {children: []},
    sh: {kind: 'shell', needs_open: 7, children: []},
  };
  assert.equal(N.treeCount(nodes, 'pm'), 6, 'scratch shells are not in the subtree read');
  assert.equal(N.treeRevs(nodes, 'pm'), 'pm:2,a:0,a1:0,b:0');
  assert.equal(N.countText(2, 5), '2 prompts · 5 items');
  assert.equal(N.countText(0, 1), '1 item');
});

test('only http(s) links are kept', () => {
  assert.equal(N.safeUrl('javascript:alert(1)'), '');
  assert.equal(N.safeUrl('https://x.test/a'), 'https://x.test/a');
});
