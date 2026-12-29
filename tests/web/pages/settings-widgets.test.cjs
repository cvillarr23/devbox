const {test} = require('node:test');
const assert = require('node:assert/strict');
const W = require('../../../app/web/pages/settings/settings-widgets.js');

test('the built-in widgets come from their file names, titled as they register', () => {
  assert.deepEqual(W.widgetsFrom(['05-needs.js', '06-todo.js', '40-usage.js', 'README.md'], {}), [
    {id: 'needs', name: 'Needs me', order: 5, builtIn: true},
    {id: 'todo', name: 'Agent todo', order: 6, builtIn: true},
    {id: 'usage', name: 'Usage', order: 40, builtIn: true},
  ]);
});

test('a widget the stored layout names but no file lists stays, so a save never drops it', () => {
  const stored = {worker: {order: ['acme-deploys', 'needs']}, pm: {order: ['needs', 'acme-deploys', 'acme-costs']}};
  assert.deepEqual(
    W.widgetsFrom(['05-needs.js'], stored).map((w) => [w.id, w.builtIn]),
    [
      ['needs', true],
      ['acme-deploys', false],
      ['acme-costs', false],
    ],
  );
  assert.deepEqual(
    W.widgetsFrom(['05-needs.js'], {worker: null}).map((w) => w.id),
    ['needs'],
  );
});
