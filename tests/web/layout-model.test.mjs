import {test} from 'node:test';
import assert from 'node:assert/strict';
import {resolveLayout, overrideOf, moved, withFold, withHidden, levelOf} from '../../app/web/ui/layout-model.js';

const widgets = ['usage', 'notes', 'needs', 'todo', 'agents', 'activity', 'work', 'settings'].map((id, i) => ({id, order: 50 - i}));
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
  const rows = resolveLayout(widgets, 'worker', {order: ['notes', 'needs', 'gone'], hidden: ['usage'], closed: {notes: false}});
  assert.deepEqual(ids(rows).slice(0, 2), ['notes', 'needs']);
  assert.equal(rows.length, widgets.length);
  assert.equal(rows.find((r) => r.widget.id === 'usage').hidden, true);
  assert.equal(rows.find((r) => r.widget.id === 'notes').closed, false);
});

test('overrideOf round-trips through resolveLayout', () => {
  const edited = withHidden(withFold(moved(resolveLayout(widgets, 'pm', null), 'notes', -1), 'work', true), 'usage', true);
  const again = resolveLayout(widgets, 'pm', overrideOf(edited));
  assert.deepEqual(again.map((r) => [r.widget.id, r.hidden, r.closed]), edited.map((r) => [r.widget.id, r.hidden, r.closed]));
});

test('moving past either end changes nothing', () => {
  const rows = resolveLayout(widgets, 'worker', null);
  assert.equal(moved(rows, rows[0].widget.id, -1), rows);
  assert.equal(moved(rows, rows.at(-1).widget.id, 1), rows);
});

test('a widget that registers defaultOpen: false starts folded, and the override can open it', () => {
  const more = [...widgets, {id: 'extra', order: 90, defaultOpen: false}];
  assert.equal(resolveLayout(more, 'worker', {}).find((r) => r.widget.id === 'extra').closed, true);
  assert.equal(resolveLayout(more, 'worker', {closed: {extra: false}}).find((r) => r.widget.id === 'extra').closed, false);
});
