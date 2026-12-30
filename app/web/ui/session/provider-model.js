// The Provider and Model fields of the New session and New child forms. Pure, apart from modelLoader and
// spendLoader, which read GET /api/providers/{id}/models and /spend through the fetchJson they are given.
const PLAN = 'plan';
const PLAN_MODELS = ['opus', 'sonnet', 'haiku'];

// The fallback descriptions match the server's GET /api/harnesses. The UI reads the server's list so
// choices, labels and controls change with the harness registry instead of checks for one agent id.
const HARNESSES = [
  {
    id: 'claude',
    label: 'Claude',
    default: true,
    efforts: ['low', 'medium', 'high', 'xhigh', 'max'],
    permission_modes: ['plan', 'auto'],
    provider_source: 'devbox',
    login_provider: PLAN,
    login_label: 'Claude plan',
    provider_in_request: true,
    plan_models: PLAN_MODELS,
    effort_always: false,
    subtitle: 'Starts Claude Code in a fresh session.',
    model_placeholder: 'opus, sonnet or haiku, or the default',
    available: true,
  },
  {
    id: 'codex',
    label: 'Codex',
    default: false,
    efforts: ['minimal', 'low', 'medium', 'high', 'xhigh'],
    permission_modes: [],
    provider_source: 'login',
    login_provider: PLAN,
    login_label: 'Codex login',
    provider_in_request: true,
    plan_models: [],
    effort_always: true,
    subtitle: 'Starts Codex in a fresh session.',
    model_placeholder: 'a codex model, or the default',
    available: true,
  },
  {
    id: 'pi',
    label: 'Pi',
    default: false,
    efforts: ['off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'],
    permission_modes: [],
    provider_source: 'login',
    login_provider: 'pi',
    login_label: 'Pi login',
    provider_in_request: false,
    plan_models: [],
    effort_always: true,
    subtitle: 'Starts Pi in a fresh session.',
    model_placeholder: 'the provider’s default model',
    available: true,
  },
];

function harnessList(harnesses) {
  return Array.isArray(harnesses) && harnesses.length ? harnesses : HARNESSES;
}

// AGENT's description from HARNESSES, falling back to the default harness for an unknown id.
function harnessFor(agent, harnesses) {
  const list = harnessList(harnesses);
  return list.find((h) => h.id === agent) || list.find((h) => h.default) || HARNESSES[0];
}

// The harnesses a form can offer: the server's list minus those its target can't run.
function availableHarnesses(harnesses) {
  return harnessList(harnesses).filter((h) => h.available !== false);
}

// The choices for AGENT: Claude's plan first, then each provider Claude Code can talk to (one with an
// anthropic_url). Harnesses with their own login offer only that login. PROVIDERS is GET /api/providers.
function providerOptions(agent, providers, harnesses) {
  const desc = harnessFor(agent, harnesses);
  if (desc.provider_source !== 'devbox') return [{value: desc.login_provider, label: desc.login_label}];
  const usable = (providers || []).filter((p) => p.config && p.config.anthropic_url && !p.error);
  return [
    {value: desc.login_provider, label: desc.login_label},
    ...usable.map((p) => ({value: p.id, label: p.config.label || p.id})),
  ];
}

// The environment's default provider when AGENT can use it, else its own login. ENV is a GET /api/environments row.
function defaultProvider(agent, env, providers, harnesses) {
  const desc = harnessFor(agent, harnesses);
  if (desc.provider_source !== 'devbox') return desc.login_provider;
  const named = env && env.config && env.config.default_provider;
  return named && providerOptions(agent, providers, harnesses).some((o) => o.value === named)
    ? named
    : desc.login_provider;
}

// Form F on the default provider of ENV for its agent, with no model or effort.
const withDefault = (f, env, providers, harnesses) => ({
  ...f,
  provider: defaultProvider(f.agent, env, providers, harnesses),
  model: '',
  effort: '',
  picked: false,
});

// Form F after its field KEY is set to VALUE. Another agent or environment starts from the default provider of
// ENV again, and another provider clears the model and effort. `picked` marks a choice the user made on the provider.
function withField(f, key, value, env, providers, harnesses) {
  const next = {...f, [key]: value};
  if (key === 'agent' || key === 'environment') return withDefault(next, env, providers, harnesses);
  if (key === 'provider') return {...next, model: '', effort: '', picked: true};
  return key === 'model' || key === 'effort' ? {...next, picked: true} : next;
}

// Form F once the environments or the providers have loaded: what the user picked meanwhile stays if the agent
// can use it, else the default provider of ENV applies.
function onceLoaded(f, env, providers, harnesses) {
  const usable = providerOptions(f.agent, providers, harnesses).some((o) => o.value === f.provider);
  return f.picked && usable ? f : withDefault(f, env, providers, harnesses);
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

// The Model field's suggestions on the plan: Claude's aliases; harnesses with their own model catalog take
// what their model list offers or any model name typed in.
const planModels = (agent, harnesses) => (harnessFor(agent, harnesses).plan_models || []).slice();

// Effort applies always where the harness supports it on every provider, or on the plan/login only.
function effortShown(agent, provider, harnesses) {
  const desc = harnessFor(agent, harnesses);
  return !!desc.effort_always || !provider || provider === desc.login_provider;
}

// The Effort field's choices for AGENT, the agent's own default first (the same lists `devbox spawn` checks).
const effortOptions = (agent, harnesses) => [
  {value: '', label: 'default'},
  ...(harnessFor(agent, harnesses).efforts || []).map((e) => ({value: e, label: e})),
];

// The Permission mode field's choices, only rendered for a harness whose description names modes.
const permissionOptions = (agent, harnesses) => [
  {value: '', label: 'auto (default)'},
  ...(harnessFor(agent, harnesses).permission_modes || []).map((m) => ({value: m, label: m})),
];

// The New session form's Agent choices: a shell, or a session that starts an available harness.
function agentChoices(harnesses, includeShell = true) {
  const items = availableHarnesses(harnesses).map((h) => ({value: h.id, label: h.label}));
  return includeShell ? [{value: '', label: 'None'}, ...items] : items;
}

// The New session form's Agent choices keyed by label, kept for callers of the default harness list.
const AGENTS = {None: '', Claude: 'claude', Codex: 'codex', Pi: 'pi'};

const sessionSubtitle = (agent, harnesses) =>
  agent ? harnessFor(agent, harnesses).subtitle : 'Opens a shell in a fresh session.';

// The request the New session form sends: a shell is POST /api/sessions; an agent is a top-level
// POST /api/spawn with its provider (`plan` for the plan or Codex login), model and effort.
// A child is always a spawn, with its parent's name in `parent`.
function sessionRequest(f, harnesses) {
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
  const desc = harnessFor(f.agent, harnesses);
  if (desc.provider_in_request) {
    body.provider = desc.provider_source === 'devbox' ? f.provider || desc.login_provider : desc.login_provider;
  }
  const model = String(f.model || '').trim();
  if (model) body.model = model;
  const prompt = String(f.prompt || '').trim();
  if (prompt) body.prompt = prompt;
  if (f.effort && effortShown(f.agent, body.provider, harnesses)) body.effort = f.effort;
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
  HARNESSES,
  harnessFor,
  availableHarnesses,
  agentChoices,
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
  permissionOptions,
  sessionSubtitle,
  sessionRequest,
  modelNote,
  modelLoader,
  spendLoader,
  hasLimit,
};
