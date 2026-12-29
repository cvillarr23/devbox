import {test} from 'node:test';
import assert from 'node:assert/strict';
import '../_load.mjs';

const {foldedTitles, setFold, mergeTick} = await import('../../../../app/web/ui/widgets/notes/notes-model.js');
const {setTask} = await import('../../../../app/web/ui/base/markdown-model.js');

test('foldedTitles ignores a malformed pref', () => {
  assert.deepEqual(foldedTitles(['A', 3, 'B']), ['A', 'B']);
  assert.deepEqual(foldedTitles('A'), []);
  assert.deepEqual(foldedTitles(undefined), []);
});

test('setFold folds and unfolds a title once', () => {
  assert.deepEqual(setFold([], 'A', false), ['A']);
  assert.deepEqual(setFold(['A'], 'A', false), ['A']);
  assert.deepEqual(setFold(['A', 'B'], 'A', true), ['B']);
});

test('mergeTick ticks the same task in the newer file', () => {
  const pending = {line: 2, label: 'two', checked: true};
  assert.equal(
    mergeTick(setTask, '# N\n- [ ] one\n- [ ] two\n- [ ] agent added\n', pending),
    '# N\n- [ ] one\n- [x] two\n- [ ] agent added\n',
  );
});

test('mergeTick gives up when the task moved or the change was not a tick', () => {
  assert.equal(mergeTick(setTask, '# N\n- [ ] other\n', {line: 2, label: 'two', checked: true}), null);
  assert.equal(mergeTick(setTask, '# N\n- [ ] two\n', null), null);
});
