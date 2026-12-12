const {test} = require('node:test');
const assert = require('node:assert/strict');
const {cardsEnabled} = require('../web/workspace-model.js');

test('auto follows the client mode; on and off force it', () => {
  assert.equal(cardsEnabled('auto', 'desktop'), false);
  assert.equal(cardsEnabled('auto', 'mobile'), true);
  assert.equal(cardsEnabled('on', 'desktop'), true);
  assert.equal(cardsEnabled('off', 'mobile'), false);
});
test('unknown or missing preference behaves as auto', () => {
  assert.equal(cardsEnabled(undefined, 'mobile'), true);
  assert.equal(cardsEnabled('bogus', 'desktop'), false);
  assert.equal(cardsEnabled('auto', undefined), false);
});
