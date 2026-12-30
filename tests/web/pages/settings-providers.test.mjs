import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {pathToFileURL} from 'node:url';
import {WEB} from '../ui/_load.mjs';

const M = await import(pathToFileURL(WEB + 'pages/settings/settings-providers-model.js').href);

const PRESETS = {
  ollama: {label: 'Ollama', anthropic_url: 'http://localhost:11434', key: 'none', models: 'ollama'},
  openrouter: {
    label: 'OpenRouter',
    anthropic_url: 'https://openrouter.ai/api',
    models: 'openrouter',
    autocompact: '500k',
    env: 'OPENROUTER_API_KEY',
  },
  'opencode-go': {
    label: 'OpenCode Go',
    anthropic_url: 'https://opencode.ai/inference/go/anthropic',
    models: 'opencode',
    env: 'OPENCODE_API_KEY',
  },
  generic: {label: 'Other compatible URL', models: 'generic'},
};

test('presets list in the design order', () => {
  assert.deepEqual(
    M.presetOptions(PRESETS).map((o) => o.value),
    ['opencode-go', 'openrouter', 'ollama', 'generic'],
  );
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
  assert.deepEqual(M.configFrom(v, '', 'v1'), {
    base_version: 'v1',
    label: 'OpenRouter',
    anthropic_url: 'https://openrouter.ai/api',
    model: 'z-ai/glm-5',
    models: 'openrouter',
    context: 200000,
    autocompact: '500k',
    api_key: 'sk-x',
  });
  assert.equal(M.configFrom({...v, mode: 'Reference', ref: 'MY_KEY'}, '', 'v1').key, 'env:MY_KEY');
  assert.equal(
    M.configFrom({...v, mode: 'Reference', ref: 'bao:secret/team/llm#api_key'}, '', 'v1').key,
    'bao:secret/team/llm#api_key',
  );
  assert.equal(M.configFrom({...v, mode: 'No key'}, '', 'v1').key, 'none');
  const kept = M.configFrom(
    {...v, mode: 'Keep current'},
    'bao:secret/users/{entity}/devbox/providers/openrouter#api_key',
    'v1',
  );
  assert.equal(kept.key, 'bao:secret/users/{entity}/devbox/providers/openrouter#api_key');
  assert.equal('api_key' in kept, false);
});

test('the Keychain is offered only where the server says there is one', () => {
  assert.deepEqual(M.keyModes(false, '', true), ['Save to Keychain', 'Reference', 'No key']);
  assert.deepEqual(M.keyModes(true, 'env:X', true), [
    'Keep current',
    'Paste key',
    'Save to Keychain',
    'Reference',
    'No key',
  ]);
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

test('the autocompact value comes from the preset or saved row, saves trimmed and checks the session format', () => {
  const preset = M.fromPreset('openrouter', PRESETS, true);
  assert.equal(preset.autocompact, '500k');
  const saved = M.editorValues('or', {anthropic_url: 'https://openrouter.ai/api', autocompact: 'off'}, false);
  assert.equal(saved.autocompact, 'off');
  const body = M.configFrom({...preset, api_key: 'k', autocompact: ' 1m '}, '', 'v1');
  assert.equal(body.autocompact, '1m');
  assert.equal('autocompact' in M.configFrom({...preset, api_key: 'k', autocompact: '  '}, '', 'v1'), false);
  for (const good of ['', 'off', 'auto', '100k', '500K', '1000000', '1m'])
    assert.equal(M.problem({...preset, api_key: 'k', autocompact: good}, true, []), '', good);
  for (const bad of ['5k', '2m', '0', '500.5k', 'lots'])
    assert.match(M.problem({...preset, api_key: 'k', autocompact: bad}, true, []), /Auto-compact is off/, bad);
});

test('badges say whether the key resolves, and rows never need the key', () => {
  assert.deepEqual(M.keyBadge({key_state: {state: 'found', detail: ''}}), ['done', 'Key found', '']);
  assert.deepEqual(M.keyBadge({key_state: {state: 'none', detail: 'No key needed'}}), ['', 'No key needed', '']);
  assert.deepEqual(M.keyBadge({key_state: {state: 'missing', detail: 'OPENROUTER_API_KEY is not set'}}), [
    '',
    'No key',
    'OPENROUTER_API_KEY is not set',
  ]);
  assert.deepEqual(M.keyBadge({key_state: {state: 'error', detail: 'not logged in'}}), [
    'bad',
    'Key error',
    'not logged in',
  ]);
  assert.deepEqual(M.keyBadge({error: 'anthropic_url: bad'}), ['bad', 'Invalid', 'anthropic_url: bad']);
  const row = {
    config: {
      anthropic_url: 'https://openrouter.ai/api',
      key: 'env:OPENROUTER_API_KEY',
      model: 'm',
      context: 1000,
      autocompact: '500k',
    },
  };
  assert.deepEqual(M.rows(row), [
    ['anthropic_url', 'https://openrouter.ai/api'],
    ['key', 'env:OPENROUTER_API_KEY'],
    ['model', 'm'],
    ['context', '1000'],
    ['autocompact', '500k'],
  ]);
});

const SPEND = {
  limit: 15,
  period: 'monthly',
  resets_at: Date.UTC(2027, 0, 1) / 1000,
  level: 'warn',
  spent: 12.4,
  key_limit: null,
};

test('a spending limit is saved as an amount and a period, only for a provider whose spend can be read', () => {
  const v = {...M.fromPreset('openrouter', PRESETS, true), api_key: 'k'};
  assert.equal(v.limit_period, 'monthly');
  assert.equal('limit_period' in M.configFrom(v, '', 'v1'), false);
  const body = M.configFrom({...v, limit_usd: ' 7.50 ', limit_period: 'weekly'}, '', 'v1');
  assert.deepEqual([body.limit_usd, body.limit_period], [7.5, 'weekly']);
  const other = M.configFrom({...v, limit_usd: '15', models: 'generic'}, '', 'v1');
  assert.equal('limit_usd' in other || 'limit_period' in other, false);
  assert.deepEqual([M.canLimit(v), M.canLimit({models: 'ollama'})], [true, false]);
});

test('editing keeps the saved limit, and a bad amount is refused only where the field shows', () => {
  const v = M.editorValues(
    'or',
    {
      anthropic_url: 'https://openrouter.ai/api',
      models: 'openrouter',
      key: 'env:X',
      limit_usd: 15,
      limit_period: 'daily',
    },
    false,
  );
  assert.deepEqual([v.limit_usd, v.limit_period], ['15', 'daily']);
  assert.equal(M.problem(v, false, []), '');
  for (const bad of ['0', '-3', '$15', '1e3', 'ten', '.'])
    assert.match(M.problem({...v, limit_usd: bad}, false, []), /spending limit/, bad);
  assert.equal(M.problem({...v, limit_usd: 'ten', models: 'ollama'}, false, []), '');
});

test('the spend reads as amounts, period and the UTC reset, with a badge from the warning level', () => {
  assert.equal(M.spendText(SPEND), '$12.40 of $15.00 this month · resets Jan 1, 00:00 UTC');
  assert.deepEqual(M.spendBadge(SPEND), ['waiting', '82% used']);
  assert.deepEqual(M.spendBadge({...SPEND, level: 'reached'}), ['bad', 'Limit reached']);
  assert.equal(M.spendBadge({...SPEND, level: 'ok'}), null);
  assert.equal(M.keyLimitText(SPEND), '');
  assert.equal(
    M.keyLimitText({key_limit: {limit: 20, remaining: 7.6, reset: 'monthly'}}),
    "The key's own limit at the provider: $20.00 monthly, $7.60 left",
  );
  assert.equal(
    M.keyLimitText({key_limit: {limit: 20, remaining: null, reset: null}}),
    "The key's own limit at the provider: $20.00",
  );
});

const OR = {anthropic_url: 'https://openrouter.ai/api', models: 'openrouter', key: 'env:X'};

test('Automatic replaces the fixed model, and empty limits are left to the defaults', () => {
  const fixed = M.editorValues('or', {...OR, model: 'z-ai/glm-5'}, false);
  assert.deepEqual([fixed.choice, fixed.model, M.isAutomatic(fixed)], ['Fixed model', 'z-ai/glm-5', false]);
  const body = M.configFrom({...fixed, choice: 'Automatic'}, 'env:X', 'v1');
  assert.equal(body.model, 'auto');
  assert.deepEqual(
    Object.keys(body).filter((k) => k.startsWith('auto_')),
    [],
  );
  const back = M.editorValues('or', {...OR, model: 'auto'}, false);
  assert.deepEqual([back.choice, back.model], ['Automatic', '']);
  assert.equal('model' in M.configFrom({...back, choice: 'Fixed model'}, 'env:X', 'v1'), false);
  assert.deepEqual(
    M.rows({config: {model: 'auto'}}).find(([k]) => k === 'model'),
    ['model', 'Automatic'],
  );
});

test('the limits survive an edit with either choice, and go when the source has no scores', () => {
  const saved = {
    auto_max_cost: 0.25,
    auto_min_score: 0,
    auto_min_gain: 5,
    auto_never: ['acme/a', 'acme/b'],
    auto_claude: true,
  };
  const v = M.editorValues('or', {...OR, model: 'm', ...saved}, false);
  assert.deepEqual([v.auto_min_score, v.auto_never, v.auto_claude], ['0', 'acme/a, acme/b', 'Include']);
  const {base_version, key, anthropic_url, models, model, ...limits} = M.configFrom(v, 'env:X', 'v1');
  assert.deepEqual(limits, saved);
  const moved = M.configFrom({...v, choice: 'Automatic', model: '', models: 'generic'}, 'env:X', 'v1');
  assert.deepEqual(
    Object.keys(moved).filter((k) => k.startsWith('auto_') || k === 'model'),
    [],
  );
});

test('a bad limit is named, only where the fields show', () => {
  const v = M.editorValues('or', OR, false);
  assert.equal(M.problem(v, false, []), '');
  assert.match(M.problem({...v, auto_max_cost: '0'}, false, []), /highest cost/);
  assert.match(M.problem({...v, auto_min_score: '-1'}, false, []), /lowest score/);
  assert.match(M.problem({...v, auto_min_gain: 'x'}, false, []), /How much better/);
  assert.equal(M.problem({...v, auto_max_cost: 'x', models: 'ollama'}, false, []), '');
});

test('the placeholders are the defaults the gateway picks with', () => {
  const source = readFileSync(new URL('../../../app/devbox/runtime/model_choice.py', import.meta.url), 'utf8');
  for (const [key, value] of Object.entries(M.LIMIT_DEFAULTS))
    assert.ok(source.includes(`'${key.slice(5)}': ${value},`), key);
});

test('a candidate reads as cost, score and context', () => {
  assert.equal(
    M.candidateText({id: 'm', cost: 0.0575, score: 51, context: 4194304}),
    '$0.06 a ticket · score 51 · 4.2M context',
  );
  assert.equal(M.candidateText({id: 'm', cost: 0.5, score: 45.5, context: null}), '$0.50 a ticket · score 45.5');
});

test("only a key read with the user's login says that it depends on it", () => {
  assert.match(M.loginNote({key_state: {state: 'found', login: 'user'}}, 'Vault'), /your Vault login/);
  assert.match(M.loginNote({key_state: {state: 'error', login: 'user'}}, 'OpenBao'), /your OpenBao login/);
  const others = [{key_state: {login: 'service'}}, {key_state: {state: 'found'}}, {key_state: null}, {error: 'bad'}];
  for (const row of others) assert.equal(M.loginNote(row, 'OpenBao'), '');
});

test('a pasted key says where it goes and who can read it', () => {
  const own = {available: true, label: 'OpenBao', keychain: false, provider_path: 'secret/devbox/providers'};
  const personal = {...own, provider_path: ''};
  assert.match(M.pasteHint('Paste a key', 'or', own), /secret\/devbox\/providers\/or\..*every session on that machine/);
  assert.match(
    M.pasteHint('Paste a key', 'or', personal),
    /your OpenBao path secret\/users\/<you>\/devbox\/providers\/or;/,
  );
  assert.match(M.pasteHint('Save to Keychain', 'or', own), /Keychain as devbox-or/);
  assert.match(M.pastedKeyNote(own), /devbox's own OpenBao path/);
  assert.match(M.pastedKeyNote(personal), /your own OpenBao path/);
  assert.equal(M.pastedKeyNote({...own, available: false}), '');
});

test('a move says what became of the old copy, and one that should have gone is an error', () => {
  const moved = (rest) => M.movedStatus('or', {ref: 'bao:secret/devbox/providers/or#api_key', detail: '', ...rest});
  assert.match(moved({old_copy: 'removed'}).text, /old copy is deleted/);
  assert.match(moved({old_copy: 'kept'}).text, /still there/);
  assert.equal(moved({old_copy: 'kept'}).err, undefined);
  const failed = moved({old_copy: 'kept', detail: 'other still uses it'});
  assert.match(failed.text, /not deleted: other still uses it/);
  assert.equal(failed.err, true);
});
