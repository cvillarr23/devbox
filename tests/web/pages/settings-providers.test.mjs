import {test} from 'node:test';
import assert from 'node:assert/strict';
import {pathToFileURL} from 'node:url';
import {WEB} from '../ui/_load.mjs';

const M = await import(pathToFileURL(WEB + 'pages/settings/settings-providers-model.js').href);

const PRESETS = {
  ollama: {label: 'Ollama', anthropic_url: 'http://localhost:11434', key: 'none', models: 'ollama'},
  openrouter: {label: 'OpenRouter', anthropic_url: 'https://openrouter.ai/api', models: 'openrouter', env: 'OPENROUTER_API_KEY'},
  'opencode-go': {label: 'OpenCode Go', anthropic_url: 'https://opencode.ai/inference/go/anthropic', models: 'opencode', env: 'OPENCODE_API_KEY'},
  generic: {label: 'Other compatible URL', models: 'generic'},
};

test('presets list in the design order', () => {
  assert.deepEqual(M.presetOptions(PRESETS).map((o) => o.value), ['opencode-go', 'openrouter', 'ollama', 'generic']);
});

test('a preset fills the editor and offers a paste only when secrets are set up', () => {
  const v = M.fromPreset('openrouter', PRESETS, true, ['openrouter']);
  assert.equal(v.id, 'openrouter-2');
  assert.equal(v.mode, 'Paste key');
  assert.equal(v.ref, 'env:OPENROUTER_API_KEY');
  assert.equal(M.fromPreset('openrouter', PRESETS, false).mode, 'Reference');
  assert.equal(M.fromPreset('ollama', PRESETS, true).mode, 'No key');
  assert.equal(M.fromPreset('generic', PRESETS, true).id, '');
  assert.deepEqual(M.keyModes(false, ''), ['Reference', 'No key']);
  assert.deepEqual(M.keyModes(true, 'env:X'), ['Keep current', 'Paste key', 'Reference', 'No key']);
});

test('the body carries the key as its mode says, and a pasted key only as api_key', () => {
  const v = {...M.fromPreset('openrouter', PRESETS, true), model: ' z-ai/glm-5 ', context: '200000', api_key: ' sk-x '};
  assert.deepEqual(M.configFrom(v, '', 'v1'), {base_version: 'v1', label: 'OpenRouter', anthropic_url: 'https://openrouter.ai/api',
    model: 'z-ai/glm-5', models: 'openrouter', context: 200000, api_key: 'sk-x'});
  assert.equal(M.configFrom({...v, mode: 'Reference', ref: 'MY_KEY'}, '', 'v1').key, 'env:MY_KEY');
  assert.equal(M.configFrom({...v, mode: 'Reference', ref: 'bao:secret/team/llm#api_key'}, '', 'v1').key, 'bao:secret/team/llm#api_key');
  assert.equal(M.configFrom({...v, mode: 'No key'}, '', 'v1').key, 'none');
  const kept = M.configFrom({...v, mode: 'Keep current'}, 'bao:secret/users/{entity}/devbox/providers/openrouter#api_key', 'v1');
  assert.equal(kept.key, 'bao:secret/users/{entity}/devbox/providers/openrouter#api_key');
  assert.equal('api_key' in kept, false);
});

test('the Keychain is offered only where the server says there is one', () => {
  assert.deepEqual(M.keyModes(false, '', true), ['Save to Keychain', 'Reference', 'No key']);
  assert.deepEqual(M.keyModes(true, 'env:X', true), ['Keep current', 'Paste key', 'Save to Keychain', 'Reference', 'No key']);
  assert.equal(M.keyModes(true, '', false).includes('Save to Keychain'), false);
  assert.equal(M.fromPreset('openrouter', PRESETS, false, [], true).mode, 'Save to Keychain');
  assert.equal(M.fromPreset('openrouter', PRESETS, true, [], true).mode, 'Paste key');
  assert.equal(M.fromPreset('ollama', PRESETS, false, [], true).mode, 'No key');
});

test('saving to the Keychain sends the key with where to put it', () => {
  const v = {...M.fromPreset('openrouter', PRESETS, false, [], true), api_key: ' sk-x '};
  const body = M.configFrom(v, '', 'v1');
  assert.equal(body.api_key, 'sk-x');
  assert.equal(body.api_key_store, 'keychain');
  assert.equal('key' in body, false);
  assert.equal('api_key_store' in M.configFrom({...v, mode: 'Paste key'}, '', 'v1'), false);
  assert.match(M.problem({...v, api_key: ''}, true, []), /Paste the key/);
});

test('the editor says what is missing before it saves', () => {
  const v = M.fromPreset('openrouter', PRESETS, true);
  assert.match(M.problem({...v, id: 'Bad Id'}, true, []), /lowercase/);
  assert.match(M.problem(v, true, ['openrouter']), /already exists/);
  assert.match(M.problem(v, true, []), /Paste the key/);
  assert.match(M.problem({...v, anthropic_url: ''}, true, []), /one URL/);
  assert.match(M.problem({...v, api_key: 'k', context: '12k'}, true, []), /whole number/);
  assert.equal(M.problem({...v, api_key: 'k'}, true, []), '');
});

test('badges say whether the key resolves, and rows never need the key', () => {
  assert.deepEqual(M.keyBadge({key_state: {state: 'found', detail: ''}}), ['done', 'Key found', '']);
  assert.deepEqual(M.keyBadge({key_state: {state: 'none', detail: 'No key needed'}}), ['', 'No key needed', '']);
  assert.deepEqual(M.keyBadge({key_state: {state: 'missing', detail: 'OPENROUTER_API_KEY is not set'}}), ['', 'No key', 'OPENROUTER_API_KEY is not set']);
  assert.deepEqual(M.keyBadge({key_state: {state: 'error', detail: 'not logged in'}}), ['bad', 'Key error', 'not logged in']);
  assert.deepEqual(M.keyBadge({error: 'anthropic_url: bad'}), ['bad', 'Invalid', 'anthropic_url: bad']);
  const row = {config: {anthropic_url: 'https://openrouter.ai/api', key: 'env:OPENROUTER_API_KEY', model: 'm', context: 1000}};
  assert.deepEqual(M.rows(row), [['anthropic_url', 'https://openrouter.ai/api'], ['key', 'env:OPENROUTER_API_KEY'], ['model', 'm'], ['context', '1000']]);
});
