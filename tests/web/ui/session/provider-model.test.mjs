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
  assert.deepEqual(P.providerOptions('claude', PROVIDERS), [
    {value: 'plan', label: 'Claude plan'},
    {value: 'ogo', label: 'OpenCode Go'},
  ]);
  assert.deepEqual(P.providerOptions('codex', PROVIDERS), [{value: 'plan', label: 'Codex login'}]);
});

test('the environment default is preselected when the agent can use it', () => {
  const env = {name: 'local', config: {type: 'local', default_provider: 'ogo'}};
  assert.equal(P.defaultProvider('claude', env, PROVIDERS), 'ogo');
  assert.equal(P.defaultProvider('codex', env, PROVIDERS), 'plan');
  assert.equal(P.defaultProvider('claude', {config: {default_provider: 'gone'}}, PROVIDERS), 'plan');
  assert.equal(P.defaultProvider('claude', undefined, PROVIDERS), 'plan');
});

test('a pick made while the lists load stays when the agent can use it; without one the default applies', () => {
  const env = {name: 'local', config: {default_provider: 'ogo'}};
  const start = {agent: 'claude', provider: 'plan', model: ''};
  const onPlan = P.withField(start, 'model', 'opus', undefined, []);
  assert.deepEqual(
    [P.onceLoaded(onPlan, env, PROVIDERS).provider, P.onceLoaded(onPlan, env, PROVIDERS).model],
    ['plan', 'opus'],
  );
  assert.equal(P.onceLoaded(P.withField(start, 'provider', 'gone', undefined, []), env, PROVIDERS).provider, 'ogo');
  assert.equal(P.onceLoaded(start, env, PROVIDERS).provider, 'ogo');
});

test('another agent or environment starts from the default provider again; another provider clears the model', () => {
  const env = {name: 'local', config: {default_provider: 'ogo'}};
  const f = {agent: 'claude', provider: 'plan', model: 'opus', effort: 'high', picked: true, name: 'web'};
  assert.deepEqual(P.withField(f, 'environment', 'local', env, PROVIDERS), {
    ...f,
    environment: 'local',
    provider: 'ogo',
    model: '',
    effort: '',
    picked: false,
  });
  assert.equal(P.withField(f, 'agent', 'codex', env, PROVIDERS).provider, 'plan');
  assert.deepEqual(P.withField(f, 'provider', 'ogo', env, PROVIDERS), {...f, provider: 'ogo', model: '', effort: ''});
  assert.deepEqual(P.withField(f, 'name', 'api', env, PROVIDERS), {...f, name: 'api'});
});

test('model rows show context, and prices only where the provider bills per token', () => {
  const m = {id: 'glm-5.3', context: 1000000, price_in: 1.4, price_out: 4.4};
  assert.deepEqual(P.modelOptions({models: [m], billing: 'per_token'}), [
    {value: 'glm-5.3', detail: '1M · $1.40/$4.40'},
  ]);
  assert.deepEqual(P.modelOptions({models: [m], billing: 'subscription'}), [{value: 'glm-5.3', detail: '1M'}]);
  assert.deepEqual(P.modelOptions({models: [{id: 'q', context: 262144}], billing: 'none'}), [
    {value: 'q', detail: '262k'},
  ]);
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
  assert.deepEqual(
    P.effortOptions('codex').map((o) => o.value),
    ['', 'minimal', 'low', 'medium', 'high', 'xhigh'],
  );
});

test('the request is a shell or a top-level spawn on the picked provider', () => {
  const f = {
    name: ' web ',
    environment: 'local',
    agent: '',
    provider: 'ogo',
    model: 'glm-5.3',
    effort: 'high',
    cwd: '',
  };
  assert.deepEqual(P.sessionRequest(f), {path: '/api/sessions', body: {name: 'web', environment: 'local'}});
  assert.deepEqual(P.sessionRequest({...f, agent: 'claude'}), {
    path: '/api/spawn',
    body: {name: 'web', environment: 'local', agent: 'claude', provider: 'ogo', model: 'glm-5.3'},
  });
  assert.deepEqual(P.sessionRequest({...f, agent: 'claude', provider: 'plan', model: '', cwd: '/w'}).body, {
    name: 'web',
    environment: 'local',
    cwd: '/w',
    agent: 'claude',
    provider: 'plan',
    effort: 'high',
  });
  assert.equal(P.sessionRequest({...f, agent: 'codex'}).body.provider, 'plan');
  assert.equal(P.sessionRequest({...f, agent: 'claude', prompt: '  fix the tests  '}).body.prompt, 'fix the tests');
  assert.equal('prompt' in P.sessionRequest({...f, agent: 'claude', prompt: '   '}).body, false);
  assert.throws(() => P.sessionRequest({...f, name: ' '}), /Name the session/);
  assert.equal(P.sessionSubtitle(''), 'Opens a shell in a fresh session.');
  assert.equal(P.sessionSubtitle('claude'), 'Starts Claude Code in a fresh session.');
  assert.equal('parent' in P.sessionRequest(f).body, false);
});

test('a child is always a spawn that names its parent', () => {
  const f = {name: 'kid', environment: 'local', agent: 'claude', provider: 'plan', model: '', effort: '', cwd: ''};
  assert.deepEqual(P.sessionRequest({...f, parent: 'pm'}), {
    path: '/api/spawn',
    body: {name: 'kid', environment: 'local', agent: 'claude', provider: 'plan', parent: 'pm'},
  });
  assert.throws(() => P.sessionRequest({...f, agent: '', parent: 'pm'}), /child session needs an agent/);
});

function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return {promise, resolve, reject};
}

test('a superseded load resolves to nothing, so a late reply never overwrites the newer list', async () => {
  const replies = [deferred(), deferred()];
  const urls = [];
  const loader = P.modelLoader((url) => {
    urls.push(url);
    return replies[urls.length - 1].promise;
  });
  const first = loader.load('ogo', 'claude', 'local');
  const second = loader.load('or', 'claude', 'box');
  replies[1].resolve({models: [{id: 'b'}]});
  replies[0].resolve({models: [{id: 'a'}]});
  assert.equal(await first, undefined);
  assert.deepEqual(await second, {models: [{id: 'b'}]});
  assert.deepEqual(urls, [
    '/api/providers/ogo/models?agent=claude&environment=local',
    '/api/providers/or/models?agent=claude&environment=box',
  ]);
});

test('cancel drops a pending load and aborts its request', async () => {
  const reply = deferred();
  let signal;
  const loader = P.modelLoader((url, options) => {
    signal = options && options.signal;
    return reply.promise;
  });
  const pending = loader.load('ogo', 'claude', 'local');
  loader.cancel();
  reply.resolve({models: []});
  assert.equal(await pending, undefined);
  assert.equal(signal && signal.aborted, true);
});

test('a network failure answers with an error and free text, and the next load retries', async () => {
  let calls = 0;
  const loader = P.modelLoader(async () => {
    calls += 1;
    if (calls === 1) throw new Error('Failed to fetch');
    return {models: [{id: 'a'}], free_text: false};
  });
  const failed = await loader.load('ogo', 'claude', 'local');
  assert.equal(failed.free_text, true);
  assert.match(failed.error, /Could not read the model list \(Failed to fetch\)/);
  assert.equal(P.modelNote(failed), failed.error);
  assert.deepEqual((await loader.load('ogo', 'claude', 'local')).models, [{id: 'a'}]);
  assert.equal(P.modelNote({models: [], free_text: true, reason: 'on the target'}), 'on the target');
});

test('the spend is asked for only with a limit, for the environment, and a late answer is dropped', async () => {
  assert.equal(P.hasLimit('or', [{id: 'or', config: {limit_usd: 15}}]), true);
  assert.equal(
    P.hasLimit('or', [
      {id: 'or', config: {}},
      {id: 'x', config: {limit_usd: 1}},
    ]),
    false,
  );
  const replies = [deferred(), deferred()];
  const urls = [];
  const loader = P.spendLoader((url) => {
    urls.push(url);
    return replies[urls.length - 1].promise;
  });
  const first = loader.load('or', 'local');
  const second = loader.load('or', 'box');
  replies[1].resolve({level: 'ok', message: ''});
  replies[0].resolve({level: 'reached', message: 'old'});
  assert.equal(await first, undefined);
  assert.equal((await second).level, 'ok');
  assert.deepEqual(urls, ['/api/providers/or/spend?environment=local', '/api/providers/or/spend?environment=box']);
});

test('a spend that cannot be fetched is unknown with the reason, not a refusal', async () => {
  const failed = await P.spendLoader(async () => {
    throw new Error('Failed to fetch');
  }).load('or', 'local');
  assert.equal(failed.level, 'unknown');
  assert.match(failed.message, /Could not check the spending limit \(Failed to fetch\)/);
});

const RATED = {
  models: [{id: 'acme/small'}],
  billing: 'per_token',
  auto: {
    pick: 'acme/better',
    candidates: [
      {id: 'acme/small', cost: 0.05, pick: false},
      {id: 'acme/better', cost: 0.0575, pick: true},
    ],
  },
};
const NONE_FIT = {
  models: [{id: 'acme/small'}],
  auto: {pick: null, candidates: [], reason: 'no model costs at most $0.01 a ticket'},
};

test('Automatic comes first with what it picks now, only where devbox can pick', () => {
  assert.deepEqual(
    P.modelOptions(RATED).map((o) => o.value),
    ['auto', 'acme/small'],
  );
  assert.deepEqual(P.modelOptions(RATED)[0], {value: 'auto', label: 'Automatic', detail: 'now acme/better · $0.06'});
  assert.equal(P.modelOptions(NONE_FIT)[0].detail, 'no model fits now');
  assert.deepEqual(
    P.modelOptions({models: [{id: 'm'}]}).map((o) => o.value),
    ['m'],
  );
  assert.equal(P.ticketCost(0.004), '<$0.01');
});

test('the field says why Automatic cannot pick, only when it would be used', () => {
  assert.match(P.autoProblem(NONE_FIT, ' auto ', false), /can’t pick a model: no model costs/);
  assert.match(P.autoProblem(NONE_FIT, '', true), /can’t pick/);
  assert.equal(P.autoProblem(NONE_FIT, '', false), '');
  assert.equal(P.autoProblem(NONE_FIT, 'acme/small', true), '');
  assert.equal(P.autoProblem(RATED, 'auto', true), '');
  assert.equal(P.autoProblem(null, 'auto', true), '');
  assert.equal(P.autoByDefault('or', [{id: 'or', config: {model: 'auto'}}]), true);
  assert.equal(
    P.autoByDefault('or', [
      {id: 'or', config: {model: 'm'}},
      {id: 'x', config: {model: 'auto'}},
    ]),
    false,
  );
});

test('Automatic is sent as auto', () => {
  const f = {name: 'web', environment: 'local', agent: 'claude', provider: 'or', model: 'auto', effort: '', cwd: ''};
  assert.equal(P.sessionRequest(f).body.model, 'auto');
});

test('Pi is described by the harness list and sends no devbox provider or permission mode', () => {
  assert.equal(P.harnessFor('pi').label, 'Pi');
  assert.deepEqual(P.providerOptions('pi', PROVIDERS), [{value: 'pi', label: 'Pi login'}]);
  assert.equal(P.defaultProvider('pi', {config: {default_provider: 'ogo'}}, PROVIDERS), 'pi');
  assert.equal(P.effortShown('pi', 'pi'), true);
  assert.equal(P.effortShown('claude', 'plan'), true);
  assert.deepEqual(
    P.effortOptions('pi').map((o) => o.value),
    ['', 'off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'],
  );
  assert.deepEqual(P.planModels('pi'), []);
  assert.deepEqual(P.permissionOptions('pi'), [{value: '', label: 'auto (default)'}]);
  assert.equal(P.sessionSubtitle('pi'), 'Starts Pi in a fresh session.');
  const f = {
    name: 'web',
    environment: 'local',
    agent: 'pi',
    provider: 'pi',
    model: 'openrouter/model-a',
    effort: 'off',
    cwd: '',
  };
  assert.deepEqual(P.sessionRequest(f), {
    path: '/api/spawn',
    body: {name: 'web', environment: 'local', agent: 'pi', model: 'openrouter/model-a', effort: 'off'},
  });
  assert.deepEqual(P.withField({...f, agent: 'claude', provider: 'ogo', picked: true}, 'agent', 'pi', {}, PROVIDERS), {
    ...f,
    agent: 'pi',
    provider: 'pi',
    model: '',
    effort: '',
    picked: false,
  });
  const picked = {...f, picked: true};
  assert.deepEqual(P.onceLoaded(picked, {}, PROVIDERS), picked);
});

test('the form lists only harnesses its target can run', () => {
  const list = [P.HARNESSES[0], {...P.HARNESSES[1], available: false}, {...P.HARNESSES[2], available: true}];
  assert.deepEqual(
    P.availableHarnesses(list).map((h) => h.id),
    ['claude', 'pi'],
  );
  assert.deepEqual(
    P.agentChoices(list).map((c) => c.value),
    ['', 'claude', 'pi'],
  );
  assert.deepEqual(
    P.agentChoices(list, false).map((c) => c.value),
    ['claude', 'pi'],
  );
  assert.deepEqual(
    P.agentChoices().map((c) => c.value),
    ['', 'claude', 'codex', 'pi'],
  );
  assert.equal(P.harnessFor('', list).id, 'claude');
  assert.equal(P.harnessFor('gone', list).id, 'claude');
});
