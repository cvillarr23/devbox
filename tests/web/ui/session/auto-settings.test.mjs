import test from 'node:test';
import assert from 'node:assert/strict';
import {
  AUTO_SETTINGS,
  workflowChoice,
  metaRequest,
  workflowRequest,
} from '../../../../app/web/ui/session/auto-settings.js';

test('a switch change PATCHes the session meta with only that key', () => {
  const {path, options} = metaRequest({name: 'a b'}, 'auto_nudge', true);
  assert.equal(path, '/api/sessions/a%20b/meta');
  assert.equal(options.method, 'PATCH');
  assert.deepEqual(JSON.parse(options.body), {auto_nudge: true});
  assert.deepEqual(
    AUTO_SETTINGS.map((s) => s.key),
    ['auto_nudge', 'auto_approve_plans'],
  );
});

test('a workflow change carries the attention rev it was made against', () => {
  const {path, options} = workflowRequest({name: 's', attention: {rev: 3}}, 'spike');
  assert.equal(path, '/api/sessions/s/attention');
  assert.deepEqual(JSON.parse(options.body), {action: 'workflow', workflow: 'spike', base_rev: 3});
  assert.deepEqual(JSON.parse(workflowRequest({name: 's'}, 'auto').options.body), {
    action: 'workflow',
    workflow: 'auto',
  });
});

test('the workflow select shows the workflow in force, else auto', () => {
  assert.equal(workflowChoice({}), 'auto');
  assert.equal(workflowChoice({attention: {workflow: 'pm'}}), 'pm');
});
