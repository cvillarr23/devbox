// Ended sessions from /api/history as graph sessions and as /history rows.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const M = await ui('session/history-model.js');

const EPIC = {provider: 'github', key: 'acme/web#120', title: 'Widgets'};
const E = (name, extra = {}) => ({
  archive: name + '-1',
  uid: 'u-' + name,
  name,
  kind: 'worker',
  parent: '',
  parent_uid: '',
  started_at: 1000,
  ended_at: 1000 + 3 * 3600 + 20 * 60,
  work_item: {},
  prs: [],
  epic: null,
  ...extra,
});
const old = E('pm-web-1', {
  kind: 'pm',
  work_item: {provider: 'github', key: 'acme/web#120'},
  epic: EPIC,
  predecessor: null,
});
const nav = E('ui-nav', {
  parent: 'pm-web-1',
  parent_uid: 'u-pm-web-1',
  work_item: {provider: 'github', key: 'acme/web#210', state: 'CLOSED', parent: EPIC},
  epic: EPIC,
  prs: [{ref: 'acme/web#224', state: 'merged'}],
});
const response = {
  range: '30d',
  total: 2,
  truncated: false,
  epics: [
    {
      epic: EPIC,
      pms: [
        {pm: old, sessions: [nav]},
        {pm: {uid: 'u-live', name: 'pm-web', live: true}, sessions: []},
      ],
    },
  ],
};

test('entries lists each ended session once, PMs included, and skips the stubs for PMs still running', () => {
  assert.deepEqual(
    M.entries(response).map((e) => e.name),
    ['pm-web-1', 'ui-nav'],
  );
});

test('an ended worker hangs under its PM by uid, greyed, with its merged PR and closed issue', () => {
  const [pm, w] = M.withHistory([], response).filter((s) => s.ended);
  assert.equal(w.parentUid, 'u-pm-web-1');
  assert.equal(w.state, 'ended');
  assert.deepEqual(
    w.prs.map((p) => [p.repo, p.n, p.state]),
    [['acme/web', 224, 'merged']],
  );
  assert.equal(w.wiState, 'CLOSED');
  assert.equal(w.epic.key, 'acme/web#120');
  assert.equal(pm.preceded, false, 'no live PM on its epic: its chain keeps a lane of its own');
});

test('an earlier PM is preceded by the live PM working its epic, or by the ended PM that names it as predecessor', () => {
  const live = [{name: 'pm-web', uid: 'u-live', key: 'Acme/Web#120', state: 'working'}];
  const pm = M.withHistory(live, response).find((s) => s.name === 'pm-web-1');
  assert.deepEqual([pm.parentUid, pm.preceded, pm.successor], ['u-live', true, 'pm-web']);
  const next = E('pm-web-2', {
    kind: 'pm',
    epic: EPIC,
    work_item: {provider: 'github', key: 'acme/web#120'},
    predecessor: 'u-pm-web-1',
  });
  const two = {
    ...response,
    epics: [
      {
        epic: EPIC,
        pms: [
          {pm: old, sessions: []},
          {pm: next, sessions: []},
        ],
      },
    ],
  };
  assert.equal(M.withHistory([], two).find((s) => s.name === 'pm-web-1').parentUid, 'u-pm-web-2');
});

test('a session the live list still holds by uid is not added again', () => {
  assert.equal(
    M.withHistory([{name: 'ui-nav', uid: 'u-ui-nav'}], response).filter((s) => s.name === 'ui-nav').length,
    1,
  );
});

test('rows say how long a session ran, its PRs and whether its issue closed; an epic links to its graph', () => {
  const r = M.row(nav);
  assert.deepEqual([r.name, r.ran, r.closed, r.prs.length, r.wi.ref], ['ui-nav', '3h 20m', true, 1, '#210']);
  assert.equal(M.duration(0, 59 * 60), '59m');
  assert.equal(M.duration(0, 26 * 3600), '1d 2h');
  assert.equal(M.duration(10, 5), '');
  assert.equal(M.graphUrl(EPIC, '30d'), '/graph?history=30d&epic=acme%2Fweb%23120');
  assert.deepEqual(M.pmHead({uid: 'u', name: 'pm-web', live: true}), {name: 'pm-web', state: 'running'});
  assert.deepEqual(M.pmHead(null), {name: 'No PM', state: ''});
});
