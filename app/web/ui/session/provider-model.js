// The Provider and Model fields of the New session and New child forms. Pure, apart from modelLoader,
// which reads GET /api/providers/{id}/models through the fetchJson it is given.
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

const tokens = (n) => (n >= 1e6 ? +(n / 1e6).toFixed(1) + 'M' : Math.round(n / 1e3) + 'k');
const price = (n) => '$' + n.toFixed(2);
const priceLabel = (m) => (m.price_in === 0 && m.price_out === 0 ? 'free' : price(m.price_in) + '/' + price(m.price_out));

// One model's detail: its context, and, where the provider bills per token, its prices per 1M tokens in and out, or `free`.
function modelDetail(model, billing) {
  const parts = [];
  if (model.context) parts.push(tokens(model.context));
  if (billing === 'per_token' && model.price_in != null && model.price_out != null) parts.push(priceLabel(model));
  return parts.join(' · ');
}

// The Model field's suggestions from a model-list RESULT: [{value, detail}].
function modelOptions(result) {
  if (!result || !Array.isArray(result.models)) return [];
  return result.models.map((m) => ({value: m.id, detail: modelDetail(m, result.billing)}));
}

// The Model field's suggestions on the plan: Claude's aliases; Codex takes its own model names as typed.
const planModels = (agent) => (agent === 'codex' ? [] : PLAN_MODELS);

// Effort applies to the plan and to Codex. A provider model may not support it, so the spawn drops it there.
const effortShown = (agent, provider) => agent === 'codex' || !provider || provider === PLAN;

const EFFORTS = {claude: ['low', 'medium', 'high', 'xhigh', 'max'], codex: ['minimal', 'low', 'medium', 'high', 'xhigh']};

// The Effort field's choices for AGENT, the agent's own default first (the same lists `devbox spawn` checks).
const effortOptions = (agent) => [{value: '', label: 'default'}, ...(EFFORTS[agent] || []).map((e) => ({value: e, label: e}))];

// The New session form's Agent choices: a shell, or a session that starts an agent.
const AGENTS = {None: '', Claude: 'claude', Codex: 'codex'};

// What the New session dialog says it does for AGENT ('' for a shell).
const sessionSubtitle = (agent) => (agent === 'codex' ? 'Starts Codex in a fresh session.'
  : agent === 'claude' ? 'Starts Claude Code in a fresh session.' : 'Opens a shell in a fresh session.');

// The request the New session form sends: a shell is POST /api/sessions; an agent is a top-level
// POST /api/spawn with its provider (`plan` for the plan or Codex login), model and effort.
function sessionRequest(f) {
  const name = String(f.name || '').trim();
  if (!name) throw new Error('Name the session');
  const body = {name, environment: f.environment};
  const cwd = String(f.cwd || '').trim();
  if (cwd) body.cwd = cwd;
  if (!f.agent) return {path: '/api/sessions', body};
  body.agent = f.agent;
  body.provider = f.agent === 'codex' ? PLAN : f.provider || PLAN;
  const model = String(f.model || '').trim();
  if (model) body.model = model;
  if (f.effort && effortShown(f.agent, body.provider)) body.effort = f.effort;
  return {path: '/api/spawn', body};
}

// What the Model field says under it: the list's error, why it takes free text, or nothing.
function modelNote(result) {
  if (!result) return '';
  if (result.error) return result.error;
  if (result.free_text) return result.reason || 'Type the model id.';
  return '';
}

// Loads model lists for the fields. Only the newest load resolves to its result; a superseded one (the
// provider, agent or environment changed) and a cancelled one resolve to undefined. A network failure
// resolves to {error}, so the field says so and stays usable as free text, and the next load retries.
function modelLoader(fetchJson) {
  let ticket = 0;
  let abort = null;
  const cancel = () => { ticket += 1; if (abort) abort.abort(); abort = null; };
  const load = async (provider, agent, environment) => {
    cancel();
    const mine = ticket;
    abort = typeof AbortController === 'function' ? new AbortController() : null;
    const url = '/api/providers/' + encodeURIComponent(provider) + '/models?agent=' + encodeURIComponent(agent) +
      '&environment=' + encodeURIComponent(environment || '');
    let result;
    try {
      result = await fetchJson(url, abort ? {signal: abort.signal} : undefined);
    } catch (e) {
      result = {models: [], free_text: true, error: 'Could not read the model list (' + ((e && e.message) || 'network error') + ').'};
    }
    return mine === ticket ? result : undefined;
  };
  return {load, cancel};
}

export {PLAN, AGENTS, providerOptions, defaultProvider, modelDetail, modelOptions, planModels, effortShown, effortOptions, sessionSubtitle,
  sessionRequest, modelNote, modelLoader};
