const {test} = require('node:test');
const assert = require('node:assert/strict');
const T = require('../../../app/web/pages/settings/settings-telemetry.js');

test('the switch is free when the stored choice or the default decides', () => {
  assert.deepEqual(T.view({enabled: false, source: 'default'}), {
    checked: false,
    disabled: false,
    note: 'Off by default. Local stats never need it.',
  });
  assert.equal(T.view({enabled: true, source: 'consent.json'}).checked, true);
  assert.equal(T.view({enabled: true, source: 'consent.json'}).disabled, false);
});

test('an env value, DO_NOT_TRACK or a config lock disables the switch and names the source', () => {
  for (const source of ['DEVBOX_TELEMETRY', 'DO_NOT_TRACK', 'config.toml']) {
    const v = T.view({enabled: false, source, locked: true});
    assert.equal(v.disabled, true);
    assert.equal(v.note, 'Set by ' + source);
  }
});

test('an unpaired install has the switch off and points at pairing', () => {
  assert.deepEqual(T.view({enabled: false, source: 'unpaired'}), {
    checked: false,
    disabled: true,
    note: 'Pair this install with a collector below to send.',
  });
});
