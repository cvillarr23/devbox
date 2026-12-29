const {test} = require('node:test');
const assert = require('node:assert/strict');
const P = require('../../../app/web/pages/settings/settings-telemetry-preview.js');

const body = {
  schema: 1,
  install: {arch: 'arm64', deploy: 'docker'},
  rows: [{day: '2026-12-25', closed: false, counters: [], histograms: [], v: 1}],
};

test('the text is the body, sorted and indented, without the view fields', () => {
  const t = P.text({...body, consent: {enabled: true}, dev: false});
  assert.deepEqual(JSON.parse(t), body);
  assert.ok(t.startsWith('{\n  "install": {\n    "arch"'));
});

test('a note says nothing is sent while telemetry is off, and one names the dev flag', () => {
  assert.match(P.view({...body, consent: {enabled: false}}).notes[0], /Nothing is sent while telemetry is off/);
  assert.deepEqual(P.view({...body, consent: {enabled: true}, dev: false}).notes, []);
  assert.match(P.view({...body, consent: {enabled: true}, dev: true}).notes[0], /DEVBOX_TELEMETRY_DEV/);
});

test('the view counts the rows', () => {
  assert.equal(P.view({...body, consent: {enabled: true}}).days, 1);
});

test('the Settings modules that mount the dialog parse as ES modules', () => {
  const {spawnSync} = require('node:child_process');
  const fs = require('node:fs');
  for (const f of ['settings-sections.js', 'telemetry-preview.js']) {
    const r = spawnSync(process.execPath, ['--check', '--input-type=module'], {
      input: fs.readFileSync('app/web/pages/settings/' + f),
    });
    assert.equal(r.status, 0, f + ': ' + r.stderr);
  }
});
