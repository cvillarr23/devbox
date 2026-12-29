const {test} = require('node:test');
const assert = require('node:assert/strict');
const D = require('../../../app/web/pages/settings/settings-dotfiles.js');

const state = (extra) => ({
  state: 'up_to_date',
  text: 'Up to date with origin/main.',
  path: '~/dotfiles',
  installer_path: 'install.sh',
  running: null,
  checked_at: 1700000000,
  last: null,
  needs_installer: false,
  ahead: 0,
  behind: 0,
  files: [],
  file_count: 0,
  ...extra,
});
const last = (extra) => ({
  kind: 'sync',
  at: 1700000000,
  outcome: 'ok',
  message: 'Pulled 1 commit. The installer finished.',
  pulled: 1,
  changed: ['zshrc'],
  files: [],
  installer: {status: 'ok', exit_code: 0, output: 'done', error: ''},
  ...extra,
});

test('no checkout set shows only the hint', () => {
  assert.deepEqual(D.view({state: 'off', path: '', running: null}), {off: true});
});

test('the badge says both that files changed and how far behind', () => {
  const shown = D.view(state({state: 'dirty', behind: 3, files: ['a', 'b'], file_count: 5}));
  assert.deepEqual(shown.badge, {tone: 'waiting', label: 'Uncommitted changes, 3 behind'});
  assert.equal(shown.more, 3);
  assert.equal(shown.canSync, true);
});

test('never checked is not shown as up to date', () => {
  assert.equal(D.view(state({state: 'unchecked', checked_at: null})).badge.label, 'Not checked yet');
  assert.equal(D.view(state({state: 'unchecked', checked_at: null})).checked, '');
});

test('sync is off where it cannot work, and stays on after a failed check', () => {
  assert.equal(D.view(state({state: 'diverged', ahead: 1, behind: 1})).canSync, false);
  assert.equal(D.view(state({state: 'dirty', ahead: 1, behind: 1})).canSync, false);
  assert.equal(D.view(state({state: 'no_upstream', ahead: null, behind: null})).canSync, false);
  assert.equal(D.view(state({state: 'error'})).canSync, true);
  assert.equal(D.view(state({installer_path: ''})).canInstall, false);
});

test('a running job shows its step, holds the buttons and hides the last result', () => {
  const shown = D.view(state({running: {kind: 'sync', step: 'pulling'}, last: last()}));
  assert.equal(shown.step, 'Syncing: pulling…');
  assert.deepEqual([shown.canSync, shown.canInstall, shown.last], [false, false, null]);
});

test('a pull that worked with a failed installer shows both', () => {
  const failed = last({
    outcome: 'failed',
    message: 'Pulled 1 commit. The installer failed (exit 7).',
    installer: {status: 'failed', exit_code: 7, output: 'boom', error: ''},
  });
  const shown = D.view(state({last: failed, needs_installer: true})).last;
  assert.equal(shown.err, true);
  assert.match(
    shown.text,
    /Pulled 1 commit\. The installer failed \(exit 7\)\. The next sync runs the installer again\./,
  );
  assert.deepEqual([shown.changed, shown.output], [['zshrc'], 'boom']);
});

test('a refused pull names the local edits and no pulled files', () => {
  const refused = last({outcome: 'failed', message: 'Stopped.', pulled: 0, files: ['zshrc'], installer: null});
  const shown = D.view(state({last: refused})).last;
  assert.deepEqual([shown.files, shown.changed, shown.output], [['zshrc'], [], '']);
});

test('the question names the checkout and the code it runs', () => {
  const sync = D.question('sync', state());
  assert.match(sync.title, /~\/dotfiles/);
  assert.match(sync.text, /install\.sh/);
  assert.match(D.question('sync', state({installer_path: ''})).text, /no installer/);
  assert.equal(D.question('install', state()).confirm, 'Run installer');
});
