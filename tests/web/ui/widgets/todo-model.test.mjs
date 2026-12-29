import {test} from 'node:test';
import assert from 'node:assert/strict';
import * as T from '../../../../app/web/ui/widgets/todo/todo-model.js';

const step = (id, state, extra = {}) => ({id, v: 1, text: id, state, ...extra});

test('the step in progress leads, then blockers, pending and done, each in list order', () => {
  const list = [
    step('a', 'done'),
    step('b', 'pending'),
    step('c', 'in_progress'),
    step('d', 'blocked'),
    step('e', 'pending'),
  ];
  assert.deepEqual(
    T.ordered(list).map((i) => i.id),
    ['c', 'd', 'b', 'e', 'a'],
  );
});

test('the badge is done of total, red while a step is blocked, and absent for an empty plan', () => {
  assert.equal(T.badge([]), null);
  assert.deepEqual(T.badge([step('a', 'done'), step('b', 'pending')]), {text: '1/2', tone: undefined});
  assert.deepEqual(T.badge([step('a', 'done'), step('b', 'blocked')]), {text: '1/2', tone: 'bad'});
  assert.deepEqual(T.badge([step('a', 'done')]), {text: '1/1', tone: 'done'});
});

test('summary finds the active step, and an unknown state counts as pending', () => {
  const s = T.summary([step('a', 'in_progress'), step('b', 'weird')]);
  assert.equal(s.active.id, 'a');
  assert.deepEqual([s.done, s.total, s.blocked], [0, 2, 0]);
});

test('a tick sends only the new state, with no base version to conflict with an agent edit', () => {
  assert.deepEqual(T.tickOps(step('a', 'pending'), true), [{op: 'update', id: 'a', fields: {state: 'done'}}]);
  assert.deepEqual(T.tickOps(step('a', 'done'), false), [{op: 'update', id: 'a', fields: {state: 'pending'}}]);
});

test('a remove names the version shown, so an agent edit conflicts instead of being deleted', () => {
  assert.deepEqual(T.removeOps(step('a', 'pending', {v: 3})), [{op: 'remove', id: 'a', base_v: 3}]);
});
