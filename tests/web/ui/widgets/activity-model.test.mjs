import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const A = await ui('widgets/activity/activity-model.js');

const agent = {session: 'api-214', pane: '0', uid: 'u1'};
const entry = (id, type, at, extra = {}) => ({id, type, at, v: 1, added_by: agent, ...extra});
const entries = [
  entry('j1', 'progress', 100, {text: 'Store done'}),
  entry('j2', 'fix', 200, {text: 'Item-level PATCH', problem: 'Ticks raced the add', pr: 'acme/web#412'}),
  entry('j3', 'note', 300, {text: 'from the dashboard', added_by: {session: 'user'}}),
  entry('j4', 'pr', 400, {
    text: 'Journal widget',
    pr: 'acme/web#413',
    state: 'merged',
    link: 'https://github.com/acme/web/pull/413',
    added_by: {session: 'auto'},
  }),
  entry('j5', 'command', 500, {command: 'node --test app/tests', output: '14 passing'}),
  entry('j6', 'decision', 600, {text: 'Edits append a record'}),
];
const ids = (rows) => rows.map((e) => e.id);

test('the curated view keeps outcome types, all keeps every type, a type keeps only that one', () => {
  assert.deepEqual(ids(A.filter(entries)), ['j6', 'j4', 'j2']);
  assert.deepEqual(ids(A.filter(entries, {view: 'all'})), ['j6', 'j5', 'j4', 'j3', 'j2', 'j1']);
  assert.deepEqual(ids(A.filter(entries, {view: 'command'})), ['j5']);
  assert.deepEqual(
    ids(A.filter(entries, {view: 'nonsense'})),
    ['j6', 'j4', 'j2'],
    'an unknown view falls back to curated',
  );
  assert.deepEqual(A.CURATED, ['decision', 'pr', 'release', 'fix', 'blocker', 'handoff']);
});

test('the author filter tells agents, the user and devbox apart', () => {
  assert.deepEqual(ids(A.filter(entries, {view: 'all', author: 'user'})), ['j3']);
  assert.deepEqual(ids(A.filter(entries, {view: 'all', author: 'auto'})), ['j4']);
  assert.deepEqual(ids(A.filter(entries, {view: 'all', author: 'agent'})), ['j6', 'j5', 'j2', 'j1']);
  assert.deepEqual(entries.map(A.authorLabel), ['api-214:0', 'api-214:0', 'you', 'devbox', 'api-214:0', 'api-214:0']);
});

test('search matches every word across text, problem, command, PR and author', () => {
  const all = (query) => ids(A.filter(entries, {view: 'all', query}));
  assert.deepEqual(all('raced patch'), ['j2']);
  assert.deepEqual(all('node'), ['j5']);
  assert.deepEqual(all('#413'), ['j4']);
  assert.deepEqual(all('api-214:0 store'), ['j1']);
  assert.equal(all('  ').length, 6);
});

test('chips offer the types present in list order, and keep the selected one with no entries', () => {
  assert.deepEqual(A.chipTypes(entries), ['note', 'command', 'pr', 'fix', 'decision', 'progress']);
  assert.deepEqual(A.chipTypes([], 'release'), ['release']);
  assert.deepEqual(A.chipTypes([], 'curated'), []);
});

test('a fix headline reads problem → fix; a PR without text falls back to its number', () => {
  assert.equal(A.headline(entries[1]), 'Ticks raced the add → Item-level PATCH');
  assert.equal(A.headline(entry('j9', 'pr', 1, {pr: 'acme/web#7'})), '#7');
  assert.equal(A.headline(entry('j9', 'note', 1, {text: '\n\nfirst\nsecond'})), 'first');
  assert.equal(
    A.headline(
      entry('j9', 'decision', 1, {text: 'Edits are **append-only**; see [the spike](https://x.dev) and `a.js`'}),
    ),
    'Edits are append-only; see the spike and a.js',
  );
});

test('a PR entry maps its live lifecycle onto the PR badge', () => {
  const pr = (state, extra) => A.prBadge(entry('p', 'pr', 1, {pr: 'acme/web#9', state, ...extra}));
  assert.deepEqual(pr('merged', {link: 'https://github.com/acme/web/pull/9'}), {
    repo: 'acme/web',
    n: 9,
    state: 'merged',
    url: 'https://github.com/acme/web/pull/9',
  });
  assert.equal(pr('draft').state, 'draft');
  assert.equal(pr('closed').state, 'closed');
  assert.deepEqual([pr('ready').state, pr('approved').state, pr(undefined).state], ['open', 'open', 'open']);
  assert.equal(pr('checks_failed').checks, 'fail');
  assert.equal(pr('merge_ready').checks, 'pass');
  assert.equal(pr('ready', {link: 'javascript:alert(1)'}).url, undefined);
  assert.equal(A.prBadge(entry('p', 'pr', 1, {pr: '#9'})), null);
});

test('a PR shows the review stage its badge cannot', () => {
  const stage = (state, type = 'pr') => A.prStage(entry('p', type, 1, {pr: 'acme/web#9', state}));
  assert.deepEqual(stage('checks_failed'), {text: 'checks failed', tone: 'bad'});
  assert.deepEqual(stage('merge_ready'), {text: 'ready to merge', tone: 'done'});
  assert.deepEqual(
    [stage('merged'), stage('draft'), stage('ready'), stage('approved', 'fix')],
    [null, null, null, null],
  );
});

test('a row expands only when it has more to show than its headline', () => {
  assert.equal(A.hasDetail(entry('n', 'note', 1, {text: 'one line'})), false);
  assert.equal(A.hasDetail(entry('n', 'note', 1, {text: 'Use **bold**'})), false);
  assert.equal(A.hasDetail(entry('n', 'note', 1, {text: 'first\nsecond'})), true);
  assert.equal(A.hasDetail(entry('c', 'command', 1, {command: 'make'})), false);
  assert.equal(A.hasDetail(entries[4]), true, 'command output');
  assert.equal(A.hasDetail(entries[1]), true, 'a fix with its problem');
  assert.equal(A.hasDetail(entry('d', 'decision', 1, {text: 'A', why: 'B'})), true);
  assert.equal(
    A.hasDetail(entry('n', 'note', 1, {text: 'See [the design](https://example.com/design)'})),
    true,
    'the link is only in the detail',
  );
});

test('journal rows carry the kind, icon, author and the actions the row offers', () => {
  const rows = entries.map(A.journalRow);
  assert.deepEqual(
    rows.map((r) => r.icon),
    ['bot', 'wrench', 'message', 'merged', 'terminal', 'split'],
  );
  assert.equal(rows[4].command, 'node --test app/tests');
  assert.equal(rows[3].link, '', 'a PR opens through its badge');
  assert.equal(
    A.journalRow(entry('p', 'pr', 1, {pr: '#12', link: 'https://github.com/acme/web/pull/12'})).link,
    'https://github.com/acme/web/pull/12',
    'a PR ref with no repo has no badge, so its link keeps a button',
  );
  assert.equal(A.journalRow(entry('l', 'link', 1, {link: 'javascript:alert(1)'})).link, '');
  assert.equal(A.journalRow(entry('l', 'link', 1, {link: 'https://example.com'})).link, 'https://example.com');
  assert.notEqual(A.journalRow({...entries[0], session: 'ui'}).key, rows[0].key, 'a subtree entry keys by session too');
});

test('a child_ended record shows its PR string', () => {
  const [row] = A.timelineRows([{at: 1, type: 'child_ended', child: 'a', state: 'done', pr: 'o/r#9'}], '');
  assert.equal(row.text, 'a ended (done) · o/r#9');
});

test('devbox reports a child starting and its PR finishing, with the PR link', () => {
  const [finished, started] = A.timelineRows(
    [
      {at: 1, type: 'child_started', child: 'a'},
      {at: 2, type: 'child_finished', child: 'a', ref: 'o/r#9', url: 'https://github.com/o/r/pull/9'},
    ],
    '',
  );
  assert.equal(started.text, 'a started');
  assert.equal(finished.text, 'a finished · o/r#9 ready, checks green');
  assert.equal(finished.url, 'https://github.com/o/r/pull/9');
  assert.ok(A.TIMELINE_TYPES.includes('child_started') && A.TIMELINE_TYPES.includes('child_finished'));
});

test('the events that woke the PM carry a badge, and the wake says what it covered', () => {
  const ev = [
    {at: 10, type: 'child_done', child: 'a'},
    {at: 11, type: 'pr', child: 'b', ref: 'o/r#1', to: 'ready'},
    {at: 12, type: 'child_ended', child: 'c'},
    {
      at: 70,
      type: 'digest',
      woke: true,
      reasons: [
        {type: 'child_ended', at: 12},
        {type: 'child_done', at: 10},
      ],
      needs: 1,
      finished: 1,
      quiet: 1,
      held_min: 1,
    },
  ];
  const rows = A.timelineRows(ev);
  assert.deepEqual(
    rows.map((r) => r.woke),
    [false, true, false, true],
  );
  assert.equal(rows[0].text, 'woke the PM: 1 need you · 1 finished · 1 quiet (held 1 min)');
  assert.equal(rows[3].text, 'a reported done');
  assert.deepEqual(A.systemRow(rows[1], 0).stage, {text: 'woke PM', tone: 'waiting'});
  assert.equal(A.systemRow(rows[2], 0).stage, null, 'quiet news has no badge');
});

test('timeline rows are newest first, filter by type and keep unknown types', () => {
  const ev = [
    {at: 1, type: 'pr', child: 'a', ref: 'o/r#5', from: null, to: 'open', url: 'https://x/5'},
    {at: 2, type: 'user_action', actor: 'user', action: 'merge', target: 'a', result: 'merged'},
    {at: 3, type: 'future_kind'},
    {at: 4, type: 'pr', ref: 'o/r#6', to: 'ready', url: 'javascript:alert(1)'},
    null,
  ];
  const rows = A.timelineRows(ev);
  assert.deepEqual(
    rows.map((r) => r.at),
    [4, 3, 2, 1],
  );
  assert.equal(rows[1].text, 'future_kind');
  assert.equal(rows[2].text, 'user merge → a (merged)');
  assert.equal(rows[3].text, 'a: o/r#5 open');
  assert.equal(rows[0].url, '', 'a non-http url is dropped');
  assert.deepEqual(
    A.timelineRows(ev, 'pr').map((r) => r.at),
    [4, 1],
  );
  assert.deepEqual(A.timelineRows(undefined), []);
});

const events = [
  {at: 250, type: 'prompt', child: 'api-214', action: 'opened', prompt_type: 'permission'},
  {at: 450, type: 'user_action', actor: 'user', action: 'merge', target: 'api-214'},
  {at: 460, type: 'brand_new'},
];

test('System off shows only journal rows; on, event rows interleave by time', () => {
  assert.deepEqual(
    A.activityRows({entries, events}).map((r) => r.key),
    ['j:j6', 'j:j4', 'j:j2'],
  );
  const rows = A.activityRows({entries, events, system: true});
  assert.deepEqual(
    rows.map((r) => r.at),
    [600, 460, 450, 400, 250, 200],
  );
  assert.deepEqual(
    rows.filter((r) => r.source === 'system').map((r) => [r.label, r.icon, r.who]),
    [
      ['brand new', 'pulse', 'system'],
      ['user action', 'user', 'system'],
      ['prompt', 'help', 'system'],
    ],
  );
});

test('search narrows system rows too, and the author filter leaves them alone', () => {
  assert.deepEqual(
    A.activityRows({entries, events, system: true, query: 'merge'}).map((r) => r.at),
    [450],
  );
  assert.deepEqual(
    A.activityRows({entries, events, system: true, query: 'prompt'}).map((r) => r.at),
    [250],
  );
  assert.deepEqual(
    A.activityRows({entries, events, system: true, author: 'user', view: 'all'}).map((r) => r.at),
    [460, 450, 300, 250],
  );
  assert.deepEqual(A.activityRows({}), []);
});

test('rows group by local day: Today, Yesterday, then the date, with the year when it differs', () => {
  const now = new Date(2026, 0, 2, 9, 0).getTime() / 1000;
  const at = (y, m, d, h, min = 0) => new Date(y, m, d, h, min).getTime() / 1000;
  const rows = [
    at(2026, 0, 2, 0, 5),
    at(2026, 0, 1, 23, 59),
    at(2026, 0, 1, 0, 1),
    at(2025, 11, 31, 23, 0),
    at(2025, 11, 14, 8),
  ].map((t, i) => ({key: String(i), at: t}));
  const groups = A.dayGroups(rows, now);
  assert.deepEqual(
    groups.map((g) => [g.label, g.rows.length]),
    [
      ['Today', 1],
      ['Yesterday', 2],
      ['Wed 31 Dec 2025', 1],
      ['Sun 14 Dec 2025', 1],
    ],
  );
  assert.equal(A.dayLabel(at(2026, 0, 1, 12), at(2026, 5, 1, 12)), 'Thu 1 Jan');
  assert.deepEqual(
    A.dayGroups([{key: 'x'}], now).map((g) => g.label),
    ['Undated'],
  );
  assert.equal(A.when(at(2026, 0, 1, 9, 5)), '09:05');
  assert.equal(A.when(undefined), '');
});

test('hostile text stays in plain fields for the view to escape', () => {
  const row = A.journalRow(entry('h', 'note', 1, {text: '<img src=x onerror=alert(1)>'}));
  assert.equal(row.title, '<img src=x onerror=alert(1)>');
});

test('subtree reads ask for the subtree, curated only its outcome types', () => {
  assert.equal(A.scopePath('mine'), '/widgets/journal?limit=0');
  assert.equal(
    A.scopePath('curated'),
    '/widgets/journal?scope=subtree&limit=0&type=decision,pr,release,fix,blocker,handoff',
  );
  assert.equal(A.scopePath('subtree'), '/widgets/journal?scope=subtree&limit=0');
});

test('merge shows own entries once, untagged, with the descendants tagged, oldest first', () => {
  const own = [entry('j1', 'note', 100), entry('j3', 'decision', 300)];
  const tree = [
    {...entry('j3', 'decision', 300), session: 'pm', depth: 0},
    {...entry('j7', 'fix', 200), session: 'ui', depth: 1},
  ];
  assert.deepEqual(
    A.merge(own, tree).map((e) => [e.session, e.id]),
    [
      [null, 'j1'],
      ['ui', 'j7'],
      [null, 'j3'],
    ],
  );
  const older = [{...entry('j0', 'decision', 50), session: 'pm', depth: 0}];
  assert.deepEqual(
    A.merge(own, older).map((e) => [e.session, e.id]),
    [
      [null, 'j0'],
      [null, 'j1'],
      [null, 'j3'],
    ],
    'an own entry only the subtree read returned is kept, untagged',
  );
  const rows = A.activityRows({entries: A.merge(own, tree), view: 'all'});
  assert.deepEqual(
    rows.map((r) => r.session),
    [null, 'ui', null],
  );
});

test('the tree signature follows each journal rev and leaves shells out', () => {
  const nodes = {
    pm: {children: ['ui', 'sh'], widget_revs: {journal: 3}},
    ui: {children: [], widget_revs: {journal: 7}},
    sh: {kind: 'shell', children: []},
  };
  assert.equal(A.treeRevs(nodes, 'pm'), 'pm:3,ui:7');
  assert.equal(A.treeRevs(nodes, 'gone'), '');
  assert.equal(A.hasChildren(nodes, 'pm'), true);
  assert.equal(A.hasChildren(nodes, 'ui'), false);
  assert.equal(A.hasChildren(undefined, 'pm'), false);
});

test('the add form puts a URL in link and a command in command; a non-http link stays text', () => {
  assert.deepEqual(A.addFields('link', ' https://x.dev '), {type: 'link', link: 'https://x.dev'});
  assert.deepEqual(A.addFields('link', 'javascript:alert(1)'), {type: 'link', text: 'javascript:alert(1)'});
  assert.deepEqual(A.addFields('command', 'make test'), {type: 'command', command: 'make test'});
  assert.deepEqual(A.addFields('decision', 'Use A'), {type: 'decision', text: 'Use A'});
  assert.equal(A.addFields('note', '   '), null);
  assert.ok(A.USER_TYPES.every((t) => A.TYPES.includes(t)) && !A.USER_TYPES.includes('pr'));
});

test('the status block shows only the parts the hand-off filled in', () => {
  assert.deepEqual(A.statusParts({goal: 'Ship it', state: ' ', next: '- tests'}), [
    ['Goal', 'Ship it'],
    ['Next', '- tests'],
  ]);
  assert.deepEqual(A.statusParts(null), []);
  assert.deepEqual(A.statusParts({goal: ''}), []);
});
