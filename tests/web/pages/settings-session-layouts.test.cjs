const {test} = require('node:test');
const assert = require('node:assert/strict');
const L = require('../../../app/web/pages/settings/settings-session-layouts.js');

const logs = {agent_width: 60, side: [{command: ''}, {command: 'tail -f app.log'}]};

test('each kind shows its default until the setting names a layout', () => {
  assert.deepEqual(
    L.KINDS.map(([kind]) => L.chosen({}, kind)),
    ['one', 'three', 'three'],
  );
  assert.equal(L.chosen({pm: 'logs'}, 'pm'), 'logs');
});

test('the pickers offer the built-in and the custom layouts', () => {
  assert.deepEqual(
    L.options({custom: {logs}}).map((o) => o.value),
    ['one', 'three', 'logs'],
  );
});

test('picking a layout keeps the rest of the setting', () => {
  assert.deepEqual(L.choose({pm: 'one', custom: {logs}}, 'child', 'logs'), {child: 'logs', pm: 'one', custom: {logs}});
});

test('deleting a layout sends the kinds that used it back to their default', () => {
  assert.deepEqual(L.without({child: 'logs', pm: 'one', manual: 'logs', custom: {logs, other: logs}}, 'logs'), {
    pm: 'one',
    custom: {other: logs},
  });
});

test('a draft turns into the layout the gateway takes, and back', () => {
  const draft = L.draftOf('logs', logs);
  assert.deepEqual(draft, {name: 'logs', width: '60', side: ['', 'tail -f app.log'], editing: true});
  assert.deepEqual(L.specOf(draft), logs);
  assert.deepEqual(L.withLayout({pm: 'one'}, draft), {pm: 'one', custom: {logs}});
});

test('a layout with no side panes gives the agent the whole width', () => {
  assert.deepEqual(L.specOf({...L.newDraft(), name: 'solo', side: []}), {agent_width: 100, side: []});
});

test('a width that is not a number reaches the gateway as typed, so it says why', () => {
  assert.equal(L.specOf({...L.newDraft(), width: 'wide'}).agent_width, 'wide');
  assert.equal(L.specOf({...L.newDraft(), width: ''}).agent_width, '');
});

test('a new layout needs a name that is not taken; an edited one keeps its own', () => {
  const value = {custom: {logs}};
  assert.match(L.draftError(value, {...L.newDraft(), name: '  '}), /name/i);
  assert.match(L.draftError(value, {...L.newDraft(), name: 'logs'}), /already/);
  assert.equal(L.draftError(value, L.draftOf('logs', logs)), '');
  assert.equal(L.draftError(value, {...L.newDraft(), name: 'fresh'}), '');
});

test('the card shows why its own save was refused, and nothing for another setting', () => {
  assert.equal(
    L.refusalOf(
      'sessions.layouts: sessions.layouts must be a valid set of layouts (layout logs: a command is (too) long)',
    ),
    'layout logs: a command is (too) long',
  );
  assert.equal(L.refusalOf('sessions.layouts: Failed to fetch'), 'Failed to fetch');
  assert.equal(L.refusalOf('spawn.limit: spawn.limit must be a number'), '');
  assert.equal(L.refusalOf(''), '');
});
