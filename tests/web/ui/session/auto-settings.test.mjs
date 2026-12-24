import test from 'node:test';
import assert from 'node:assert/strict';
import {autoEntries} from '../../../../app/web/ui/session/auto-settings.js';

test('each entry shows its state and flips it', () => {
  const sent = [];
  const entries = autoEntries({auto_nudge: true, auto_approve_plans: false}, (p) => sent.push(p));
  assert.deepEqual(entries.map((e) => e.label), ['Auto-nudge when stalled: on', 'Auto-approve plans: off']);
  entries.forEach((e) => e.run());
  assert.deepEqual(sent, [{auto_nudge: false}, {auto_approve_plans: true}]);
});
