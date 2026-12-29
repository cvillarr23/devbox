const {test} = require('node:test');
const assert = require('node:assert/strict');
const C = require('../../../app/web/pages/settings/settings-collector.js');

const NOW = Date.UTC(2026, 11, 24, 12, 0, 0);

test('rows say what an install last reported, when, and whether its token is gone', () => {
  const found = C.rows(
    [
      {
        name: 'laptop',
        token: true,
        last_push: NOW / 1000 - 3 * 3600,
        last_install: {devbox_version: '0.33.0', deploy: 'native', platform: 'darwin'},
      },
      {name: 'server', token: true, last_push: null, last_install: null},
      {
        name: 'old',
        token: false,
        last_push: NOW / 1000 - 5 * 86400,
        last_install: {devbox_version: '0.30.1', deploy: 'docker', platform: 'linux'},
      },
    ],
    NOW,
  );
  assert.deepEqual(found, [
    {name: 'laptop', meta: 'v0.33.0 · native · darwin · last push 3 h ago', token: true},
    {name: 'server', meta: 'never pushed', token: true},
    {name: 'old', meta: 'v0.30.1 · docker · linux · last push 5 days ago · token revoked', token: false},
  ]);
});

test("the name check matches the collector's rule", () => {
  const installs = [{name: 'laptop'}];
  assert.equal(C.nameError('', installs), '');
  assert.equal(C.nameError('work-mac', installs), '');
  for (const bad of ['-x', 'Upper', 'a'.repeat(33), 'dot.ted']) assert.match(C.nameError(bad, installs), /lowercase/);
  assert.equal(C.nameError('this', installs), 'this is reserved.');
  assert.equal(C.nameError('all', installs), 'all is reserved.');
  assert.equal(C.nameError('laptop', installs), 'laptop already exists.');
});

test('pause choices set a UTC time or resume', () => {
  assert.equal(C.pauseUntil('24h', NOW), '2026-12-25T12:00:00Z');
  assert.equal(C.pauseUntil('7d', NOW), '2026-12-31T12:00:00Z');
  assert.equal(C.pauseUntil('', NOW), null);
  assert.equal(C.pauseNote('2026-12-25T12:00:00Z'), 'Senders pause until 2026-12-25 12:00 UTC.');
  assert.equal(C.pauseNote(null), 'Senders push hourly.');
});

test('the export note says whether a token exists and how old it is', () => {
  assert.match(C.exportNote(null, NOW), /No export token/);
  assert.equal(C.exportNote({created: NOW / 1000 - 3 * 3600}, NOW), 'An export token exists, created 3 h ago.');
});
