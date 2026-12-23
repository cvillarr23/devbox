import {test} from 'node:test';
import assert from 'node:assert/strict';
import {emptyForm, shownPrs, withPr, withoutPr, workBody} from '../../../../app/web/ui/session/work-model.js';

const meta = {title: 'Billing', work_item: {key: 'acme/web#9'}, prs: ['acme/web#12']};

test('an unchanged form saves nothing', () => {
  assert.equal(workBody(meta, emptyForm(meta)), null);
});

test('only changed fields are sent, and an empty work item clears it', () => {
  assert.deepEqual(workBody(meta, {...emptyForm(meta), title: ' New '}), {title: 'New'});
  assert.deepEqual(workBody(meta, {...emptyForm(meta), issue: ''}), {issue: ''});
});

test('adding and removing PRs sends the differences, compared without case', () => {
  let form = withPr(meta, emptyForm(meta), ' acme/api#7 ').form;
  form = withoutPr(meta, form, 'Acme/Web#12');
  assert.deepEqual(shownPrs(meta, form), ['acme/api#7']);
  assert.deepEqual(workBody(meta, form), {add_pr: ['acme/api#7'], remove_pr: ['Acme/Web#12']});
});

test('removing a PR that was only added in the form sends nothing', () => {
  const added = withPr(meta, emptyForm(meta), 'acme/api#7').form;
  assert.equal(workBody(meta, withoutPr(meta, added, 'acme/api#7')), null);
});

test('re-adding a removed stored PR cancels the removal', () => {
  const removed = withoutPr(meta, emptyForm(meta), 'acme/web#12');
  assert.equal(workBody(meta, withPr(meta, removed, 'acme/web#12').form), null);
});

test('a bad or duplicate PR is refused with a message', () => {
  assert.match(withPr(meta, emptyForm(meta), 'nope').error, /owner\/repo#N/);
  assert.match(withPr(meta, emptyForm(meta), 'ACME/web#12').error, /already listed/);
});

test('a PR the agent recorded meanwhile is not removed by the save', () => {
  const form = withPr(meta, emptyForm(meta), 'acme/api#7').form;
  const later = {...meta, prs: [...meta.prs, 'acme/api#8']};
  assert.deepEqual(workBody(later, form), {add_pr: ['acme/api#7']});
});

test('a title or work item the agent changed meanwhile is not saved back by a PR-only edit', () => {
  const form = withPr(meta, emptyForm(meta), 'acme/api#7').form;
  const later = {...meta, title: 'Agent title', work_item: {key: 'acme/web#10'}};
  assert.deepEqual(workBody(later, form), {add_pr: ['acme/api#7']});
});
