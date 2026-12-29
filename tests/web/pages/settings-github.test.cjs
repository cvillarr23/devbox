const {test} = require('node:test');
const assert = require('node:assert/strict');
const G = require('../../../app/web/pages/settings/settings-github.js');

test('rows name the account and its scopes, or say no one is logged in', () => {
  assert.deepEqual(
    G.rows({
      host: 'github.com',
      logged_in: true,
      user: 'octo',
      scopes: 'repo, workflow',
      token_source: '/home/u/.config/gh/hosts.yml',
      env_token: '',
    }),
    [
      ['Account', 'octo'],
      ['Host', 'github.com'],
      ['Scopes', 'repo, workflow'],
      ['Token stored in', '/home/u/.config/gh/hosts.yml'],
    ],
  );
  assert.deepEqual(G.rows({host: 'github.com', logged_in: false, env_token: ''}), [
    ['Account', 'Not logged in'],
    ['Host', 'github.com'],
  ]);
});

test('a token in the gateway environment is named and locks the buttons with a note', () => {
  const s = {
    host: 'github.com',
    logged_in: true,
    user: 'octo',
    scopes: 'repo',
    token_source: 'GH_TOKEN',
    env_token: 'GH_TOKEN',
  };
  assert.deepEqual(G.rows(s).at(-1), ['Token from', "GH_TOKEN in the gateway's environment"]);
  assert.match(G.envNote(s), /^GH_TOKEN is set in the gateway's environment, and it wins/);
  assert.equal(G.envNote({env_token: ''}), '');
});

test('each login state has its note', () => {
  assert.equal(G.loginNote({state: 'idle'}), null);
  assert.equal(G.loginNote(undefined), null);
  assert.match(G.loginNote({state: 'pending', expires_in: 840}).text, /valid for 14 more min/);
  assert.equal(G.loginNote({state: 'done'}).ok, true);
  for (const state of ['expired', 'denied', 'cancelled']) assert.equal(G.loginNote({state}).err, true);
  assert.equal(G.loginNote({state: 'failed', error: 'HTTP 502'}).text, 'Login failed: HTTP 502');
});

test('the target sessions run on gets a row, and a push is offered while it lacks the login', () => {
  const s = {
    host: 'github.com',
    logged_in: true,
    user: 'octo',
    scopes: 'repo',
    token_source: 'hosts.yml',
    env_token: '',
    target: {environment: 'workers', logged_in: false, env_token: ''},
  };
  assert.deepEqual(G.rows(s).at(-1), ['On workers, where sessions run', 'Not logged in']);
  assert.equal(G.canPush(s), true);
  assert.equal(G.canPush({...s, target: {environment: 'workers', logged_in: true, user: 'octo'}}), false);
  assert.equal(G.canPush({...s, logged_in: false}), false);
  assert.equal(G.canPush({...s, target: undefined}), false);
  assert.deepEqual(G.rows({...s, target: {environment: 'workers', error: 'target offline'}}).at(-1), [
    'On workers, where sessions run',
    'target offline',
  ]);
});

test('the login note says whether the target got the login', () => {
  assert.match(G.loginNote({state: 'done', target: 'workers'}).text, /on the gateway and on workers/);
  const failed = G.loginNote({state: 'done', target: 'workers', target_error: 'target offline'});
  assert.equal(failed.err, true);
  assert.match(failed.text, /not on workers: target offline/);
});

test('the PR watcher row says whether the gateway can read GitHub', () => {
  const s = {host: 'github.com', logged_in: false, env_token: ''};
  assert.deepEqual(G.rows(s), [
    ['Account', 'Not logged in'],
    ['Host', 'github.com'],
  ]);
  assert.deepEqual(G.rows({...s, watcher: {ok: true, kind: null, reason: ''}}).at(-1), [
    'PR watcher',
    'Reading GitHub',
  ]);
  assert.deepEqual(G.rows({...s, watcher: {ok: false, kind: 'auth', reason: 'not logged in'}}).at(-1), [
    'PR watcher',
    "Can't read GitHub: not logged in",
  ]);
});

test('a pending login is marked as pending, not as a success', () => {
  const note = G.loginNote({state: 'pending', expires_in: 840});
  assert.equal(note.pending, true);
  assert.equal(Boolean(note.ok), false);
});

test('each other environment gets a row that says whether it receives the login', () => {
  const s = {
    logged_in: true,
    others: [
      {environment: 'builder', sent: false},
      {environment: 'lab', sent: true},
    ],
  };
  assert.deepEqual(G.otherRows(s), [
    {environment: 'builder', meta: 'Not sent', action: 'Send login'},
    {environment: 'lab', meta: 'Receives the login', action: 'Send again'},
  ]);
  assert.deepEqual(G.otherRows({logged_in: true}), []);
});

test('the logout confirm names every environment that loses the login', () => {
  assert.equal(G.loggedOutOn({}), '');
  assert.equal(G.loggedOutOn({target: {environment: 'workers'}}), ' and on workers');
  assert.equal(
    G.loggedOutOn({
      target: {environment: 'workers'},
      others: [
        {environment: 'builder', sent: false},
        {environment: 'lab', sent: true},
      ],
    }),
    ' and on workers, lab',
  );
  assert.equal(G.loggedOutOn({others: [{environment: 'lab', sent: true}]}), ' and on lab');
});

test('environments a login or logout did not reach are named', () => {
  const failed = G.loginNote({state: 'done', target: 'workers', other_errors: {lab: 'target offline'}});
  assert.equal(failed.err, true);
  assert.equal(failed.text, 'Logged in on the gateway, but not on lab: target offline');
  assert.equal(
    G.loginNote({state: 'done', target: 'workers', target_error: 'no helper', other_errors: {lab: 'target offline'}})
      .text,
    'Logged in on the gateway, but not on workers: no helper; lab: target offline',
  );
  assert.equal(G.loginNote({state: 'done', other_errors: {}}).ok, true);
});

test('a target an environment no longer names is warned about, never as logged out', () => {
  assert.equal(
    G.staleNote({environment: 'builder', target: 'ssh old.example'}),
    'builder may still be logged in on ssh old.example, its old target. Run gh auth logout there.',
  );
});
