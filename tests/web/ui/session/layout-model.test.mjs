import {test} from 'node:test';
import assert from 'node:assert/strict';
import {
  resolveLayout,
  overrideOf,
  moved,
  withFold,
  withHidden,
  levelOf,
  saveLayout,
  failedSave,
  retryOf,
} from '../../../../app/web/ui/session/layout-model.js';

const widgets = ['usage', 'notes', 'needs', 'todo', 'agents', 'activity', 'work', 'settings'].map((id, i) => ({
  id,
  order: 50 - i,
}));
const ids = (rows) => rows.map((r) => r.widget.id);

test('defaults put Needs me first, keep Activity open and fold Agent todo and Notes', () => {
  for (const level of ['worker', 'pm']) {
    const rows = resolveLayout(widgets, level, {});
    assert.equal(ids(rows)[0], 'needs');
    const closed = Object.fromEntries(rows.map((r) => [r.widget.id, r.closed]));
    assert.deepEqual([closed.activity, closed.todo, closed.notes, closed.needs], [false, true, true, false]);
  }
  assert.equal(levelOf(true), 'pm');
  assert.equal(levelOf(false), 'worker');
});

test('an override sets order, visibility and fold; a widget it does not name still shows', () => {
  const rows = resolveLayout(widgets, 'worker', {
    order: ['notes', 'needs', 'gone'],
    hidden: ['usage'],
    closed: {notes: false},
  });
  assert.deepEqual(ids(rows).slice(0, 2), ['notes', 'needs']);
  assert.equal(rows.length, widgets.length);
  assert.equal(rows.find((r) => r.widget.id === 'usage').hidden, true);
  assert.equal(rows.find((r) => r.widget.id === 'notes').closed, false);
});

test('overrideOf round-trips through resolveLayout', () => {
  const edited = withHidden(
    withFold(moved(resolveLayout(widgets, 'pm', null), 'notes', -1), 'work', true),
    'usage',
    true,
  );
  const again = resolveLayout(widgets, 'pm', overrideOf(edited));
  assert.deepEqual(
    again.map((r) => [r.widget.id, r.hidden, r.closed]),
    edited.map((r) => [r.widget.id, r.hidden, r.closed]),
  );
});

test('moving past either end changes nothing', () => {
  const rows = resolveLayout(widgets, 'worker', null);
  assert.equal(moved(rows, rows[0].widget.id, -1), rows);
  assert.equal(moved(rows, rows.at(-1).widget.id, 1), rows);
});

test('a widget that registers defaultOpen: false starts folded, and the override can open it', () => {
  const more = [...widgets, {id: 'extra', order: 90, defaultOpen: false}];
  assert.equal(resolveLayout(more, 'worker', {}).find((r) => r.widget.id === 'extra').closed, true);
  assert.equal(
    resolveLayout(more, 'worker', {closed: {extra: false}}).find((r) => r.widget.id === 'extra').closed,
    false,
  );
});

test('saveLayout applies the change to the layout its own read returned, not the page copy', async () => {
  const fresh = overrideOf(moved(resolveLayout(widgets, 'worker', null), 'work', -1));
  const written = [];
  const next = await saveLayout({
    change: (r) => withHidden(r, 'usage', true),
    widgets,
    level: 'worker',
    refresh: async () => ({data: {layout: fresh}}), // the page copy is stale: a newer read overtook this one
    stored: () => ({}),
    write: async (layout) => {
      written.push(layout);
    },
  });
  assert.deepEqual(next.order, fresh.order);
  assert.deepEqual(next.hidden, ['usage']);
  assert.deepEqual(written, [next]);
});

// A fake server: write() stores the layout, and can lose the reply after storing it.
function fakeStore(initial = {}) {
  const s = {layout: initial, writes: [], lose: false, other: null};
  s.refresh = async () => ({fresh: true, data: {layout: s.layout}});
  s.stored = () => s.layout;
  s.write = async (l) => {
    s.writes.push(l);
    s.layout = l;
    if (s.lose) throw new Error('network');
  };
  return s;
}
const base = (s) => ({widgets, level: 'worker', refresh: s.refresh, stored: s.stored, write: s.write});
const moveNotes = (r) => moved(r, 'notes', -1);
const order = (s) => ids(resolveLayout(widgets, 'worker', s.layout));

test('Retry after a committed move whose reply was lost sends nothing and moves Notes once', async () => {
  const s = fakeStore();
  const before = order(s).indexOf('notes');
  s.lose = true;
  const err = await saveLayout({change: moveNotes, ...base(s)}).catch((e) => e);
  const record = failedSave(err, {change: moveNotes});
  s.lose = false;
  s.writes.length = 0;
  await saveLayout({...retryOf(record), ...base(s)});
  assert.equal(s.writes.length, 0);
  assert.equal(order(s).indexOf('notes'), before - 1);
});

test('Retry after a write that never committed applies the change once', async () => {
  const s = fakeStore();
  const before = order(s).indexOf('notes');
  const failing = {
    ...base(s),
    write: async () => {
      throw new Error('refused');
    },
  };
  const record = failedSave(await saveLayout({change: moveNotes, ...failing}).catch((e) => e), {change: moveNotes});
  assert.equal(record.retryable, true);
  await saveLayout({...retryOf(record), ...base(s)});
  assert.equal(order(s).indexOf('notes'), before - 1);
});

test("Retry keeps another tab's later edit: it conflicts instead of overwriting", async () => {
  const s = fakeStore();
  s.lose = true;
  const record = failedSave(await saveLayout({change: moveNotes, ...base(s)}).catch((e) => e), {change: moveNotes});
  s.lose = false;
  s.writes.length = 0;
  s.layout = {...s.layout, hidden: ['usage']}; // another tab hides Usage after the committed move
  const err = await saveLayout({...retryOf(record), ...base(s)}).catch((e) => e);
  assert.equal(err.conflict, true);
  assert.equal(failedSave(err, {}).retryable, false);
  assert.equal(s.writes.length, 0);
  assert.deepEqual(s.layout.hidden, ['usage']);
});

test('a read that a newer one overtook is repeated until it is the freshest', async () => {
  const stale = overrideOf(resolveLayout(widgets, 'worker', null));
  const newer = overrideOf(moved(resolveLayout(widgets, 'worker', null), 'work', -1));
  const reads = [
    {fresh: false, data: {layout: stale}},
    {fresh: true, data: {layout: newer}},
  ];
  const written = [];
  const next = await saveLayout({
    change: (r) => withHidden(r, 'usage', true),
    widgets,
    level: 'worker',
    refresh: async () => reads.shift(),
    stored: () => stale,
    write: async (l) => {
      written.push(l);
    },
  });
  assert.deepEqual(next.order, newer.order);
  assert.equal(written.length, 1);
});

test('a Retry whose read fails writes nothing and keeps the attempt', async () => {
  const s = fakeStore();
  s.lose = true;
  const record = failedSave(await saveLayout({change: moveNotes, ...base(s)}).catch((e) => e), {change: moveNotes});
  s.lose = false;
  s.writes.length = 0;
  const down = {
    ...base(s),
    refresh: async () => {
      throw new Error('offline');
    },
  };
  const err = await saveLayout({...retryOf(record), ...down}).catch((e) => e);
  assert.equal(s.writes.length, 0);
  assert.deepEqual(failedSave(err, {change: moveNotes}).attempt, record.attempt);
});

test('no save is written from a read that every try found overtaken', async () => {
  const s = fakeStore();
  const err = await saveLayout({
    change: moveNotes,
    ...base(s),
    refresh: async () => ({fresh: false, data: {layout: {}}}),
  }).catch((e) => e);
  assert.match(err.message, /kept changing/);
  assert.equal(s.writes.length, 0);
});

test('an uncommitted Reset can be retried, and a changed set of hidden ids is a conflict', async () => {
  const custom = overrideOf(moved(resolveLayout(widgets, 'worker', null), 'notes', -1));
  const s = fakeStore(custom);
  const failing = {
    ...base(s),
    write: async () => {
      throw new Error('refused');
    },
  };
  const record = failedSave(await saveLayout({literal: {}, ...failing}).catch((e) => e), {literal: {}});
  await saveLayout({...retryOf(record), ...base(s)});
  assert.deepEqual(s.layout, {});
  s.layout = {...custom, hidden: ['gone-widget']}; // an id no widget has: still a change
  const err = await saveLayout({...retryOf(record), ...base(s)}).catch((e) => e);
  assert.equal(err.conflict, true);
});

test('the user default sits between the built-in defaults and the session override', () => {
  const mine = {order: ['notes', 'needs'], hidden: ['usage'], closed: {needs: true, notes: false}};
  const rows = resolveLayout(widgets, 'worker', {}, mine);
  assert.deepEqual(ids(rows).slice(0, 2), ['notes', 'needs']);
  assert.equal(rows.find((r) => r.widget.id === 'usage').hidden, true);
  assert.equal(rows.find((r) => r.widget.id === 'needs').closed, true);
  assert.equal(rows.find((r) => r.widget.id === 'notes').closed, false); // built-in default folds Notes
  const own = resolveLayout(widgets, 'worker', {order: ['needs'], hidden: [], closed: {needs: false}}, mine);
  assert.equal(ids(own)[0], 'needs');
  assert.equal(own.find((r) => r.widget.id === 'usage').hidden, false);
  assert.equal(own.find((r) => r.widget.id === 'needs').closed, false);
  assert.deepEqual(ids(resolveLayout(widgets, 'worker', {}, undefined)), ids(resolveLayout(widgets, 'worker', {})));
});

test('a layout edit starts from the user default when the session has no override', () => {
  const mine = {order: ['notes'], hidden: [], closed: {}};
  const edited = overrideOf(withHidden(resolveLayout(widgets, 'worker', {}, mine), 'usage', true));
  assert.equal(edited.order[0], 'notes');
  assert.deepEqual(edited.hidden, ['usage']);
});
