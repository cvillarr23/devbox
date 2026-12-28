import test from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const P = await ui('session/provider-model.js');

const PROVIDERS = [
  {id: 'ogo', config: {label: 'OpenCode Go', anthropic_url: 'https://opencode.ai/inference/go/anthropic'}},
  {id: 'codex-only', config: {responses_url: 'https://llm.example.com/v1'}},
  {id: 'broken', config: {anthropic_url: 'x'}, error: 'anthropic_url: bad'},
];

test('claude offers the plan first, then each provider with an anthropic_url; codex only its login', () => {
  assert.deepEqual(P.providerOptions('claude', PROVIDERS), [{value: 'plan', label: 'Claude plan'}, {value: 'ogo', label: 'OpenCode Go'}]);
  assert.deepEqual(P.providerOptions('codex', PROVIDERS), [{value: 'plan', label: 'Codex login'}]);
});

test('the environment default is preselected when the agent can use it', () => {
  const env = {name: 'local', config: {type: 'local', default_provider: 'ogo'}};
  assert.equal(P.defaultProvider('claude', env, PROVIDERS), 'ogo');
  assert.equal(P.defaultProvider('codex', env, PROVIDERS), 'plan');
  assert.equal(P.defaultProvider('claude', {config: {default_provider: 'gone'}}, PROVIDERS), 'plan');
  assert.equal(P.defaultProvider('claude', undefined, PROVIDERS), 'plan');
});

test('model rows show context, and prices only where the provider bills per token', () => {
  const m = {id: 'glm-5.3', context: 1000000, price_in: 1.4, price_out: 4.4};
  assert.deepEqual(P.modelOptions({models: [m], billing: 'per_token'}), [{value: 'glm-5.3', detail: '1M · $1.40/$4.40'}]);
  assert.deepEqual(P.modelOptions({models: [m], billing: 'subscription'}), [{value: 'glm-5.3', detail: '1M'}]);
  assert.deepEqual(P.modelOptions({models: [{id: 'q', context: 262144}], billing: 'none'}), [{value: 'q', detail: '262k'}]);
  assert.deepEqual(P.modelOptions({models: [{id: 'local'}], billing: 'none'}), [{value: 'local', detail: ''}]);
  assert.deepEqual(P.modelOptions(null), []);
});

test('a model priced 0 in and out on a per-token provider reads as free', () => {
  const m = {id: 'z-ai/glm-5.3:free', context: 1000000, price_in: 0, price_out: 0};
  assert.equal(P.modelDetail(m, 'per_token'), '1M · free');
  assert.equal(P.modelDetail({id: 'big-pickle', price_in: 0, price_out: 0}, 'per_token'), 'free');
  assert.equal(P.modelDetail({...m, price_out: 4.4}, 'per_token'), '1M · $0.00/$4.40');
  assert.equal(P.modelDetail(m, 'subscription'), '1M');
});

test('effort shows on the plan and for codex, not on a provider', () => {
  assert.equal(P.effortShown('claude', 'plan'), true);
  assert.equal(P.effortShown('claude', 'ogo'), false);
  assert.equal(P.effortShown('codex', 'plan'), true);
  assert.deepEqual(P.effortOptions('codex').map((o) => o.value), ['', 'minimal', 'low', 'medium', 'high', 'xhigh']);
});

test('the request is a shell or a top-level spawn on the picked provider', () => {
  const f = {name: ' web ', environment: 'local', agent: '', provider: 'ogo', model: 'glm-5.3', effort: 'high', cwd: ''};
  assert.deepEqual(P.sessionRequest(f), {path: '/api/sessions', body: {name: 'web', environment: 'local'}});
  assert.deepEqual(P.sessionRequest({...f, agent: 'claude'}), {path: '/api/spawn',
    body: {name: 'web', environment: 'local', agent: 'claude', provider: 'ogo', model: 'glm-5.3'}});
  assert.deepEqual(P.sessionRequest({...f, agent: 'claude', provider: 'plan', model: '', cwd: '/w'}).body,
    {name: 'web', environment: 'local', cwd: '/w', agent: 'claude', provider: 'plan', effort: 'high'});
  assert.equal(P.sessionRequest({...f, agent: 'codex'}).body.provider, 'plan');
  assert.throws(() => P.sessionRequest({...f, name: ' '}), /Name the session/);
  assert.equal(P.sessionSubtitle(''), 'Opens a shell in a fresh session.');
  assert.equal(P.sessionSubtitle('claude'), 'Starts Claude Code in a fresh session.');
});

function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return {promise, resolve, reject};
}

test('a superseded load resolves to nothing, so a late reply never overwrites the newer list', async () => {
  const replies = [deferred(), deferred()];
  const urls = [];
  const loader = P.modelLoader((url) => { urls.push(url); return replies[urls.length - 1].promise; });
  const first = loader.load('ogo', 'claude', 'local');
  const second = loader.load('or', 'claude', 'box');
  replies[1].resolve({models: [{id: 'b'}]});
  replies[0].resolve({models: [{id: 'a'}]});
  assert.equal(await first, undefined);
  assert.deepEqual(await second, {models: [{id: 'b'}]});
  assert.deepEqual(urls, ['/api/providers/ogo/models?agent=claude&environment=local', '/api/providers/or/models?agent=claude&environment=box']);
});

test('cancel drops a pending load and aborts its request', async () => {
  const reply = deferred();
  let signal;
  const loader = P.modelLoader((url, options) => { signal = options && options.signal; return reply.promise; });
  const pending = loader.load('ogo', 'claude', 'local');
  loader.cancel();
  reply.resolve({models: []});
  assert.equal(await pending, undefined);
  assert.equal(signal && signal.aborted, true);
});

test('a network failure answers with an error and free text, and the next load retries', async () => {
  let calls = 0;
  const loader = P.modelLoader(async () => { calls += 1; if (calls === 1) throw new Error('Failed to fetch'); return {models: [{id: 'a'}], free_text: false}; });
  const failed = await loader.load('ogo', 'claude', 'local');
  assert.equal(failed.free_text, true);
  assert.match(failed.error, /Could not read the model list \(Failed to fetch\)/);
  assert.equal(P.modelNote(failed), failed.error);
  assert.deepEqual((await loader.load('ogo', 'claude', 'local')).models, [{id: 'a'}]);
  assert.equal(P.modelNote({models: [], free_text: true, reason: 'on the target'}), 'on the target');
});

test('the spend is asked for only with a limit, for the environment, and a late answer is dropped', async () => {
  assert.equal(P.hasLimit('or', [{id: 'or', config: {limit_usd: 15}}]), true);
  assert.equal(P.hasLimit('or', [{id: 'or', config: {}}, {id: 'x', config: {limit_usd: 1}}]), false);
  const replies = [deferred(), deferred()];
  const urls = [];
  const loader = P.spendLoader((url) => { urls.push(url); return replies[urls.length - 1].promise; });
  const first = loader.load('or', 'local');
  const second = loader.load('or', 'box');
  replies[1].resolve({level: 'ok', message: ''});
  replies[0].resolve({level: 'reached', message: 'old'});
  assert.equal(await first, undefined);
  assert.equal((await second).level, 'ok');
  assert.deepEqual(urls, ['/api/providers/or/spend?environment=local', '/api/providers/or/spend?environment=box']);
});

test('a spend that cannot be fetched is unknown with the reason, not a refusal', async () => {
  const failed = await P.spendLoader(async () => { throw new Error('Failed to fetch'); }).load('or', 'local');
  assert.equal(failed.level, 'unknown');
  assert.match(failed.message, /Could not check the spending limit \(Failed to fetch\)/);
});
