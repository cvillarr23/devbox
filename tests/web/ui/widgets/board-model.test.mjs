import {test} from 'node:test';
import assert from 'node:assert/strict';
import * as B from '../../../../app/web/ui/widgets/board/board-model.js';

const node = (name, extra = {}) => ({
  name,
  title: '',
  kind: '',
  state: 'working',
  children: [],
  prompts: [],
  prs: [],
  widget_revs: {},
  ...extra,
});

const BOARD = {
  root: 'wm',
  rev: 4,
  items: [
    {id: 'b1', v: 1, kind: 'effort', effort: 'pm-api', uid: 'u-api'},
    {id: 'b2', v: 1, kind: 'dep', effort: 'pm-api', uid: 'u-api', on: 'pm-ui', on_uid: 'u-ui', note: 'keys'},
    {id: 'b3', v: 1, kind: 'effort', effort: 'pm-gone', uid: 'u-gone'},
    {id: 'b5', v: 1, kind: 'effort', effort: 'pm-away', uid: 'u-away'},
  ],
  stale: [{id: 'b3', v: 1, kind: 'effort', effort: 'pm-gone', uid: 'u-gone'}],
  efforts: [
    {session: 'pm-api', uid: 'u-api', priority: 1},
    {session: 'pm-docs', uid: 'u-docs', priority: 2},
    {session: 'pm-ui', uid: 'u-ui', priority: 3},
  ],
  decisions: [],
};

test('a PR summary becomes the PR component props, with its checks', () => {
  assert.deepEqual(
    B.prProps({
      ref: 'acme/web#412',
      lifecycle: 'draft',
      url: 'https://github.com/acme/web/pull/412',
      checks: 'PENDING',
    }),
    {repo: 'acme/web', n: 412, state: 'draft', url: 'https://github.com/acme/web/pull/412', checks: 'pending'},
  );
  assert.equal(B.prProps({ref: 'acme/web#1', lifecycle: 'checks_failed', checks: 'SUCCESS'}).checks, 'fail');
  assert.deepEqual(B.prProps({ref: 'acme/web#1', lifecycle: 'changes_requested'}).stage, {
    text: 'changes requested',
    tone: 'bad',
  });
  assert.deepEqual(B.prProps({ref: 'acme/web#1', lifecycle: 'merge_ready'}).stage, {
    text: 'ready to merge',
    tone: 'done',
  });
  assert.equal(B.prProps({ref: 'acme/web#1', lifecycle: 'ready'}).stage, undefined);
  assert.equal(B.prProps({ref: 'acme/web#1', lifecycle: 'ready', url: 'javascript:alert(1)'}).url, undefined);
  assert.equal(B.prProps({ref: 'not a ref'}), null);
});

test('a work manager gets a board: a grandchild, or a board written before; shells do not count', () => {
  const nodes = {
    wm: node('wm', {children: ['pm', 'sh']}),
    pm: node('pm', {children: ['w']}),
    w: node('w'),
    sh: node('sh', {kind: 'shell', children: ['w']}),
  };
  assert.equal(B.hasBoard(nodes, 'wm'), true);
  assert.equal(B.hasBoard(nodes, 'pm'), false);
  assert.equal(B.hasBoard({...nodes, pm: node('pm')}, 'wm'), false);
  assert.equal(
    B.hasBoard({...nodes, pm: node('pm'), wm: node('wm', {children: ['pm'], widget_revs: {board: 2}})}, 'wm'),
    true,
  );
  assert.equal(B.hasBoard({}, 'wm'), false);
});

test('the signature moves with what the board shows, not with activity or usage', () => {
  const nodes = {wm: node('wm', {children: ['pm']}), pm: node('pm')};
  const before = B.signature(nodes, 'wm');
  assert.equal(
    B.signature({...nodes, pm: {...nodes.pm, last_activity_at: 5, usage: {context: 9}, typing: true}}, 'wm'),
    before,
  );
  for (const change of [
    {state: 'waiting'},
    {needs_open: 1},
    {prompts: [{id: '0-1'}]},
    {widget_revs: {status: 3}},
    {prs: [{ref: 'a/b#1', lifecycle: 'merged'}]},
    {todo: {done: 1, total: 2}},
    {title: 'API'},
  ]) {
    assert.notEqual(B.signature({...nodes, pm: {...nodes.pm, ...change}}, 'wm'), before, JSON.stringify(change));
  }
});

test('only a complete board response is drawn', () => {
  assert.equal(B.isBoard(BOARD), true);
  assert.equal(B.isBoard({}), false);
  assert.equal(B.isBoard(null), false);
  assert.equal(B.isBoard({efforts: [], decisions: null, items: []}), false);
});

test('the phone line sums workers, waiting ones and blockers', () => {
  assert.equal(
    B.workerSummary({
      workers: [
        {state: 'waiting', blockers: 1},
        {state: 'working', blockers: 0},
        {state: 'working', blockers: 1},
      ],
    }),
    '3 workers · 1 waiting · 2 blockers',
  );
  assert.equal(B.workerSummary({workers: [{state: 'idle', blockers: 0}]}), '1 worker');
  assert.equal(B.workerSummary({workers: []}), 'No workers');
});

test('the status line is the state, else the goal, on one line', () => {
  assert.equal(B.statusLine({goal: 'Ship it', state: 'Store\n  in progress'}), 'Store in progress');
  assert.equal(B.statusLine({goal: 'Ship it', state: ''}), 'Ship it');
  assert.equal(B.statusLine(null), '');
});

test('decision rows take the Needs-me row shape, shared keys as one row', () => {
  const group = {
    session: 'pm-api',
    rows: [
      {
        key: 'v2',
        text: 'Ship v2?',
        items: [
          {session: 'pm-api', id: 'n1', v: 1, text: 'Ship v2?'},
          {session: 'api-1', id: 'n4', v: 2, text: 'Ship v2?'},
        ],
      },
    ],
    prompts: [{session: 'api-1'}],
  };
  const [row] = B.decisionRows(group);
  assert.deepEqual([row.id, row.key, row.kind, row.sessions], ['pm-api/n1', 'v2', 'decide', ['pm-api', 'api-1']]);
  assert.equal(B.decisionCount({decisions: [group, {rows: [], prompts: [{}, {}]}]}), 4);
  assert.equal(B.groupLabel(group, {efforts: [{session: 'pm-api', title: 'API', priority: 2}]}), 'API · P2');
  assert.equal(B.groupLabel({session: null}, BOARD), 'Across efforts');
});

test('moving an effort swaps it with its neighbour, and not past either end', () => {
  assert.deepEqual(B.moved(BOARD, 2, -1), ['pm-api', 'pm-ui', 'pm-docs']);
  assert.deepEqual(B.moved(BOARD, 0, 1), ['pm-docs', 'pm-api', 'pm-ui']);
  assert.equal(B.moved(BOARD, 0, -1), null);
  assert.equal(B.moved(BOARD, 2, 1), null);
});

test('the order write lists every effort, keeps ids, detached PMs and live deps, and drops ended entries', () => {
  const items = B.orderItems(BOARD, ['pm-ui', 'pm-api', 'pm-docs']);
  assert.deepEqual(
    items.map((i) => [i.id, i.kind, i.effort, i.uid]),
    [
      [undefined, 'effort', 'pm-ui', 'u-ui'],
      ['b1', 'effort', 'pm-api', 'u-api'],
      [undefined, 'effort', 'pm-docs', 'u-docs'],
      ['b5', 'effort', 'pm-away', 'u-away'],
      ['b2', 'dep', 'pm-api', 'u-api'],
    ],
  );
  assert.deepEqual(B.unnamed(BOARD), []);
  assert.deepEqual(B.unnamed({...BOARD, efforts: [...BOARD.efforts, {session: 'pm-ending', uid: ''}]}), ['pm-ending']);
});

test('a part-way failure names what was already written', () => {
  assert.equal(
    B.partialNote(['pm-api'], 'api-467', 'HTTP 502'),
    'Not saved for api-467: HTTP 502. Already closed (and their agents told): pm-api.',
  );
  assert.equal(B.partialNote([], 'pm-api', 409), 'Not saved for pm-api: 409.');
});

test('the signature moves when a PM is replaced under the same name', () => {
  const nodes = {wm: node('wm', {children: ['pm']}), pm: node('pm', {uid: 'a'})};
  assert.notEqual(B.signature({...nodes, pm: {...nodes.pm, uid: 'b'}}, 'wm'), B.signature(nodes, 'wm'));
});

test('a lost response is not reported as a failed save', () => {
  assert.match(B.partialNote([], 'pm-api', 'could not reach devbox', 0), /may or may not be saved/);
  assert.match(B.partialNote(['a'], 'b', 'nope', 500), /^Not saved for b: nope\./);
});

test('a board is current only at the tree signature it was read at', () => {
  assert.equal(B.boardIsCurrent('s1', 's1'), true);
  assert.equal(B.boardIsCurrent('s1', 's2'), false);
  assert.equal(B.boardIsCurrent('', ''), false);
});
