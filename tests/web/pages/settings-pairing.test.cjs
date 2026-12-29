const {test} = require('node:test');
const assert = require('node:assert/strict');
const P = require('../../../app/web/pages/settings/settings-pairing.js');

const NOW = Date.UTC(2026, 11, 24, 12, 0, 0);
const S = NOW / 1000;
const FORM = {url: 'https://devbox.example.com', token: 'dbxp_abc', access_id: '', access_secret: ''};

test('an unpaired install shows no rows, and the collector refusing the token says so', () => {
  assert.deepEqual(P.view({paired: false}, NOW), {paired: false, rows: [], notes: []});
  const v = P.view({paired: false, unpaired_by_collector: true}, NOW);
  assert.equal(v.notes.length, 1);
  assert.match(v.notes[0].text, /Unpaired by the collector/);
  assert.equal(v.notes[0].err, true);
});

test('a paired install shows the host, the pushes and the Access token, never a token value', () => {
  const v = P.view(
    {
      paired: true,
      collector_host: 'devbox.example.com',
      paired_at: S - 3 * 3600,
      last_push: S - 120,
      last_result: 'ok',
      next_push: S + 1800,
      access_set: true,
      consent: {enabled: true},
    },
    NOW,
  );
  assert.deepEqual(v.rows, [
    ['Collector', 'devbox.example.com'],
    ['Paired', '3 h ago'],
    ['Last push', '2 min ago'],
    ['Next push', '2026-12-24 12:30 UTC'],
    ['Access service token', 'set'],
  ]);
  const off = P.view(
    {
      paired: true,
      collector_host: 'h',
      paired_at: S,
      last_push: S - 60,
      last_result: 'http_503',
      next_push: S,
      consent: {enabled: false},
    },
    NOW,
  );
  assert.deepEqual(off.rows.slice(2), [
    ['Last push', '1 min ago (http 503)'],
    ['Next push', 'not scheduled'],
  ]);
  assert.deepEqual(P.view({paired: true, collector_host: 'h', consent: {enabled: true}}, NOW).rows[3], [
    'Next push',
    'within a minute',
  ]);
});

test('a pause, an outdated schema and the dev flag each get a note', () => {
  const v = P.view(
    {paired: true, collector_host: 'h', paused_until: S + 86400, outdated: true, dev: true, consent: {enabled: true}},
    NOW,
  );
  assert.deepEqual(
    v.notes.map((n) => !!n.err),
    [true, false, false],
  );
  assert.match(v.notes[0].text, /Update devbox/);
  assert.equal(v.notes[1].text, 'Paused by the collector until 2026-12-25 12:00 UTC.');
  assert.match(v.notes[2].text, /DEVBOX_TELEMETRY_DEV/);
});

test("the URL check matches the gateway's rule", () => {
  assert.equal(P.urlError('', false), '');
  assert.equal(P.urlError('https://devbox.example.com', false), '');
  assert.equal(P.urlError('https://devbox.example.com/', false), '');
  assert.match(P.urlError('http://127.0.0.1:7681', false), /must be https/);
  assert.equal(P.urlError('http://127.0.0.1:7681', true), '');
  assert.match(P.urlError('http://devbox.example.com', true), /must be https/);
  for (const bad of [
    'https://devbox.example.com/api',
    'https://u:p@devbox.example.com',
    'https://devbox.example.com/?x=1',
  ])
    assert.match(P.urlError(bad, false), /address only/);
  assert.match(P.urlError('devbox.example.com', false), /like https/);
});

test('the form needs a URL, a dbxp_ token and both halves of an Access token', () => {
  assert.equal(P.formError(FORM, false), '');
  assert.match(P.formError({...FORM, token: ''}, false), /Enter the collector URL/);
  assert.match(P.formError({...FORM, token: 'ghp_x'}, false), /starts with dbxp_/);
  assert.match(P.formError({...FORM, access_id: 'id.access'}, false), /both its client ID and its secret/);
  assert.equal(P.formError({...FORM, access_id: 'id.access', access_secret: 's'}, false), '');
});

test('the pair body is trimmed and carries the Access pair only when set', () => {
  assert.deepEqual(P.pairBody({...FORM, url: ' https://devbox.example.com ', token: ' dbxp_abc\n'}), {
    url: 'https://devbox.example.com',
    token: 'dbxp_abc',
  });
  assert.deepEqual(P.pairBody({...FORM, access_id: 'id', access_secret: 's'}), {
    url: FORM.url,
    token: 'dbxp_abc',
    access_id: 'id',
    access_secret: 's',
  });
});
