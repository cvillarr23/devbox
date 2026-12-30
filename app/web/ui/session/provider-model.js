// The Provider and Model fields of the New session and New child forms. Pure, apart from modelLoader and
// spendLoader, which read GET /api/providers/{id}/models and /spend through the fetchJson they are given.
const PLAN = 'plan';
const PLAN_MODELS = ['opus', 'sonnet', 'haiku'];

// The choices for AGENT: Claude's plan first, then each provider Claude Code can talk to (one with an
// anthropic_url). Codex runs on its own login only. PROVIDERS is the GET /api/providers listing's rows.
function providerOptions(agent, providers) {
  if (agent === 'codex') return [{value: PLAN, label: 'Codex login'}];
  const usable = (providers || []).filter((p) => p.config && p.config.anthropic_url && !p.error);
  return [{value: PLAN, label: 'Claude plan'}, ...usable.map((p) => ({value: p.id, label: p.config.label || p.id}))];
}

// The environment's default provider when AGENT can use it, else the plan. ENV is a GET /api/environments row.
function defaultProvider(agent, env, providers) {
  const named = env && env.config && env.config.default_provider;
  return named && providerOptions(agent, providers).some((o) => o.value === named) ? named : PLAN;
}

// Form F on the default provider of ENV for its agent, with no model or effort.
const withDefault = (f, env, providers) => ({
  ...f,
  provider: defaultProvider(f.agent, env, providers),
  model: '',
  effort: '',
  picked: false,
});

// Form F after its field KEY is set to VALUE. Another agent or environment starts from the default provider of
// ENV again, and another provider clears the model and effort. `picked` marks a choice the user made on the provider.
function withField(f, key, value, env, providers) {
  const next = {...f, [key]: value};
  if (key === 'agent' || key === 'environment') return withDefault(next, env, providers);
  if (key === 'provider') return {...next, model: '', effort: '', picked: true};
  return key === 'model' || key === 'effort' ? {...next, picked: true} : next;
}

// Form F once the environments or the providers have loaded: what the user picked meanwhile stays if the agent
// can use it, else the default provider of ENV applies.
function onceLoaded(f, env, providers) {
  const usable = providerOptions(f.agent, providers).some((o) => o.value === f.provider);
  return f.picked && usable ? f : withDefault(f, env, providers);
}

const tokens = (n) => (n >= 1e6 ? +(n / 1e6).toFixed(1) + 'M' : Math.round(n / 1e3) + 'k');
const price = (n) => '$' + n.toFixed(2);
const priceLabel = (m) =>
  m.price_in === 0 && m.price_out === 0 ? 'free' : price(m.price_in) + '/' + price(m.price_out);

// One model's detail: its context, and, where the provider bills per token, its prices per 1M tokens in and out, or `free`.
function modelDetail(model, billing) {
  const parts = [];
  if (model.context) parts.push(tokens(model.context));
  if (billing === 'per_token' && model.price_in != null && model.price_out != null) parts.push(priceLabel(model));
  return parts.join(' · ');
}

// The model name that asks devbox to pick a low-cost model when the session starts.
const AUTO = 'auto';

// The estimated cost of a typical small ticket.
const ticketCost = (n) => (n > 0 && n < 0.01 ? '<$0.01' : price(n));

// The Automatic suggestion with what it picks now, for a provider devbox can pick a model on (RESULT.auto).
function autoOption(result) {
  if (!result.auto) return [];
  const pick = (result.auto.candidates || []).find((c) => c.pick);
  return [
    {value: AUTO, label: 'Automatic', detail: pick ? `now ${pick.id} · ${ticketCost(pick.cost)}` : 'no model fits now'},
  ];
}

// The Model field's suggestions from a model-list RESULT: [{value, label?, detail}], Automatic first.
function modelOptions(result) {
  if (!result || !Array.isArray(result.models)) return [];
  return [...autoOption(result), ...result.models.map((m) => ({value: m.id, detail: modelDetail(m, result.billing)}))];
}

// Whether sessions on PROVIDER that name no model get a picked one, as Settings says.
const autoByDefault = (provider, providers) =>
  (providers || []).some((p) => p.id === provider && !!p.config && p.config.model === AUTO);

// Why a session with MODEL typed in the field would be refused: Automatic is asked for, or is the default
// (BYDEFAULT) of an empty field, and nothing can be picked now. '' otherwise.
function autoProblem(result, model, byDefault) {
  const typed = String(model || '').trim();
  const wanted = typed === AUTO || (!typed && byDefault);
  const nothingFits = result && result.auto && !result.auto.pick;
  return wanted && nothingFits ? 'Automatic can’t pick a model: ' + result.auto.reason : '';
}

// The Model field's suggestions on the plan: Claude's aliases; Codex takes its own model names as typed.
const planModels = (agent) => (agent === 'codex' ? [] : PLAN_MODELS);

// Effort applies to the plan and to Codex. A provider model may not support it, so the spawn drops it there.
const effortShown = (agent, provider) => agent === 'codex' || !provider || provider === PLAN;

const EFFORTS = {
  claude: ['low', 'medium', 'high', 'xhigh', 'max'],
  codex: ['minimal', 'low', 'medium', 'high', 'xhigh'],
};

// The Effort field's choices for AGENT, the agent's own default first (the same lists `devbox spawn` checks).
const effortOptions = (agent) => [
  {value: '', label: 'default'},
  ...(EFFORTS[agent] || []).map((e) => ({value: e, label: e})),
];

// The New session form's Agent choices: a shell, or a session that starts an agent.
const AGENTS = {None: '', Claude: 'claude', Codex: 'codex'};

// What the New session dialog says it does for AGENT ('' for a shell).
const SUBTITLES = {
  codex: 'Starts Codex in a fresh session.',
  claude: 'Starts Claude Code in a fresh session.',
};
const sessionSubtitle = (agent) => SUBTITLES[agent] || 'Opens a shell in a fresh session.';

// The request the New session form sends: a shell is POST /api/sessions; an agent is a top-level
// POST /api/spawn with its provider (`plan` for the plan or Codex login), model and effort.
// A child is always a spawn, with its parent's name in `parent`.
function sessionRequest(f) {
  const name = String(f.name || '').trim();
  if (!name) throw new Error('Name the session');
  const body = {name, environment: f.environment};
  const cwd = String(f.cwd || '').trim();
  if (cwd) body.cwd = cwd;
  if (!f.agent) {
    if (f.parent) throw new Error('A child session needs an agent');
    return {path: '/api/sessions', body};
  }
  body.agent = f.agent;
  body.provider = f.agent === 'codex' ? PLAN : f.provider || PLAN;
  const model = String(f.model || '').trim();
  if (model) body.model = model;
  const prompt = String(f.prompt || '').trim();
  if (prompt) body.prompt = prompt;
  if (f.effort && effortShown(f.agent, body.provider)) body.effort = f.effort;
  if (f.parent) body.parent = f.parent;
  return {path: '/api/spawn', body};
}

// What the Model field says under it: the list's error, why it takes free text, or nothing.
function modelNote(result) {
  if (!result) return '';
  if (result.error) return result.error;
  if (result.free_text) return result.reason || 'Type the model id.';
  return '';
}

// Only the newest load resolves to its result; a superseded one (the provider, agent or environment
// changed) and a cancelled one resolve to undefined. URLFOR makes the request's URL from load's
// arguments, and FAILED the result of a network failure from its reason, so the next load can retry.
function newestLoader(fetchJson, urlFor, failed) {
  let ticket = 0;
  let abort = null;
  const cancel = () => {
    ticket += 1;
    if (abort) abort.abort();
    abort = null;
  };
  const load = async (...args) => {
    cancel();
    const mine = ticket;
    abort = typeof AbortController === 'function' ? new AbortController() : null;
    let result;
    try {
      result = await fetchJson(urlFor(...args), abort ? {signal: abort.signal} : undefined);
    } catch (e) {
      result = failed((e && e.message) || 'network error');
    }
    return mine === ticket ? result : undefined;
  };
  return {load, cancel};
}

const providerUrl = (provider, what) => '/api/providers/' + encodeURIComponent(provider) + '/' + what;

// load(provider, agent, environment): the Model field's list. After a failure the field takes free text.
const modelLoader = (fetchJson) =>
  newestLoader(
    fetchJson,
    (provider, agent, environment) =>
      providerUrl(
        provider,
        'models?agent=' + encodeURIComponent(agent) + '&environment=' + encodeURIComponent(environment || ''),
      ),
    (reason) => ({models: [], free_text: true, error: 'Could not read the model list (' + reason + ').'}),
  );

// load(provider, environment): what the provider's key has spent of its spending limit.
const spendLoader = (fetchJson) =>
  newestLoader(
    fetchJson,
    (provider, environment) => providerUrl(provider, 'spend?environment=' + encodeURIComponent(environment || '')),
    (reason) => ({level: 'unknown', error: reason, message: 'Could not check the spending limit (' + reason + ').'}),
  );

// Whether PROVIDER has a spending limit in the listing, so its spend is only asked for when there is one.
const hasLimit = (provider, providers) =>
  (providers || []).some((p) => p.id === provider && !!(p.config && p.config.limit_usd));

export {
  PLAN,
  AUTO,
  AGENTS,
  providerOptions,
  defaultProvider,
  withField,
  onceLoaded,
  tokens,
  ticketCost,
  modelDetail,
  modelOptions,
  autoByDefault,
  autoProblem,
  planModels,
  effortShown,
  effortOptions,
  sessionSubtitle,
  sessionRequest,
  modelNote,
  modelLoader,
  spendLoader,
  hasLimit,
};
