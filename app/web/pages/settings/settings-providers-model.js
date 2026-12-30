// Settings > Providers, the pure part: what each provider row shows and the body the editor saves.
// The section itself is in settings-providers.js. A key never reaches the page: rows carry only the
// reference and whether it resolves.

import {tokens, ticketCost} from '../../ui/session/provider-model.js';

export const BUILT_IN = 'Claude plan · Codex login';
export const MODEL_SOURCES = [
  {value: '', label: 'Type a model name'},
  {value: 'openrouter', label: 'OpenRouter'},
  {value: 'opencode', label: 'OpenCode'},
  {value: 'ollama', label: 'Ollama'},
  {value: 'generic', label: 'GET /v1/models'},
];
const TEXT = ['label', 'anthropic_url', 'responses_url', 'model', 'small_model'];
// The sources whose spend devbox can read, so a provider with one can have a spending limit.
const LIMIT_SOURCES = ['openrouter'];
export const LIMIT_PERIODS = [
  {value: 'daily', label: 'Daily'},
  {value: 'weekly', label: 'Weekly'},
  {value: 'monthly', label: 'Monthly'},
];
// The sources whose list has prices and scores, so devbox can pick a model on a provider with one.
const CHOICE_SOURCES = ['openrouter'];
export const AUTOMATIC = 'Automatic';
export const MODEL_CHOICES = ['Fixed model', AUTOMATIC];
export const CLAUDE_CHOICES = ['Leave out', 'Include'];
// What an empty limit means: the defaults of devbox.runtime.model_choice.
export const LIMIT_DEFAULTS = {auto_max_cost: '0.5', auto_min_score: '45', auto_min_gain: '3'};
const PRESET_ORDER = ['opencode-go', 'opencode', 'openrouter', 'ollama', 'generic'];

// The key badge for a row: [tone, text, detail]. A provider whose entry doesn't validate shows that error instead.
export function keyBadge(row) {
  if (row.error) return ['bad', 'Invalid', row.error];
  const state = row.key_state || {state: 'missing', detail: ''};
  if (state.state === 'found') return ['done', 'Key found', ''];
  if (state.state === 'none') return ['', 'No key needed', ''];
  if (state.state === 'error') return ['bad', 'Key error', state.detail];
  return ['', 'No key', state.detail];
}

// What a row says when its key is read with the user's own login, which expires, or ''. A helper from before
// service account logins doesn't say which login it used.
export function loginNote(row, label) {
  if (row.error || (row.key_state || {}).login !== 'user') return '';
  return `Read with your ${label} login: new sessions can't start on it once that login expires.`;
}

// Where a pasted key is stored, for the field's hint.
export function pasteHint(mode, id, {label, provider_path: own}) {
  if (mode === 'Save to Keychain')
    return `Saved to this Mac's Keychain as devbox-${id}; devbox keeps only the reference.`;
  if (own)
    return `Saved to devbox's own ${label} path ${own}/${id}. It works without your login, and every session on that machine can read it.`;
  return `Saved to your ${label} path secret/users/<you>/devbox/providers/${id}; devbox keeps only the reference.`;
}

// Where the page's intro says a pasted key can go on this install.
export function pastedKeyNote({available, label, keychain, provider_path: own}) {
  const path = own ? `devbox's own ${label} path` : `your own ${label} path`;
  const places = [available && path, keychain && "this Mac's Keychain"].filter(Boolean);
  return places.length ? ` A pasted key goes to ${places.join(' or ')}.` : '';
}

// The status after a key moved, from the answer's `moved`. A copy that was meant to go but didn't is an error to act on.
export function movedStatus(id, {ref, old_copy: copy, detail}) {
  const done = `Moved the key of ${id} to ${ref}.`;
  if (copy === 'removed') return {text: `${done} Your old copy is deleted.`};
  if (detail) return {text: `${done} Your old copy was not deleted: ${detail}`, err: true};
  return {text: `${done} Your old copy is still there.`};
}

// [label, value] rows describing one provider; pure, for the tests.
export function rows(row) {
  const c = row.config || {};
  const out = [
    ['anthropic_url', c.anthropic_url],
    ['responses_url', c.responses_url],
    ['key', c.key || 'not set'],
    ['model', c.model === 'auto' ? AUTOMATIC : c.model],
    ['small_model', c.small_model],
    ['context', c.context && String(c.context)],
    ['autocompact', c.autocompact && String(c.autocompact)],
  ];
  return out.filter(([, value]) => value);
}

export const canLimit = (values) => LIMIT_SOURCES.includes(values.models);
export const canChoose = (values) => CHOICE_SOURCES.includes(values.models);
export const isAutomatic = (values) => canChoose(values) && values.choice === AUTOMATIC;

// "$0.06 a ticket · score 51 · 4.2M context" for one of the models that fit.
export const candidateText = (c) =>
  [`${ticketCost(c.cost)} a ticket`, `score ${c.score}`, c.context && `${tokens(c.context)} context`]
    .filter(Boolean)
    .join(' · ');

const usd = (n) => '$' + n.toFixed(2);
const THIS = {daily: 'today', weekly: 'this week', monthly: 'this month'};
// The windows are UTC days, so the reset is shown in UTC too.
const resetText = (at) =>
  new Date(at * 1000).toLocaleDateString('en-US', {timeZone: 'UTC', month: 'short', day: 'numeric'}) + ', 00:00 UTC';

// "$12.40 of $15.00 this month · resets Jan 1, 00:00 UTC" from a GET /api/providers/{id}/spend answer.
export const spendText = (s) =>
  `${usd(s.spent)} of ${usd(s.limit)} ${THIS[s.period]} · resets ${resetText(s.resets_at)}`;

// The limit set on the key at the provider, in words, or '' without one.
export function keyLimitText(s) {
  const k = s.key_limit;
  if (!k) return '';
  return `The key's own limit at the provider: ${usd(k.limit)}${k.reset ? ' ' + k.reset : ''}${k.remaining == null ? '' : `, ${usd(k.remaining)} left`}`;
}

// [tone, text] of the badge for a spend answer, or null while there is nothing to flag.
export function spendBadge(s) {
  if (s.level === 'reached') return ['bad', 'Limit reached'];
  return s.level === 'warn' ? ['waiting', Math.floor((100 * s.spent) / s.limit) + '% used'] : null;
}

// Add provider's choices, in the order the design shows them.
export function presetOptions(presets) {
  const ids = [
    ...PRESET_ORDER.filter((id) => presets[id]),
    ...Object.keys(presets).filter((id) => !PRESET_ORDER.includes(id)),
  ];
  return ids.map((id) => ({value: id, label: presets[id].label || id}));
}

// The two modes that take a pasted key.
export const PASTE_MODES = ['Paste key', 'Save to Keychain'];

// The key modes the editor offers: Paste only when OpenBao or Vault is set up, Keychain only on a native
// macOS install, Keep only when editing one that has a key.
export function keyModes(secretsAvailable, current, keychain = false) {
  return [
    ...(current ? ['Keep current'] : []),
    ...(secretsAvailable ? ['Paste key'] : []),
    ...(keychain ? ['Save to Keychain'] : []),
    'Reference',
    'No key',
  ];
}

// The editor's starting values for an existing provider, or for a preset when adding.
export function editorValues(id, config, secretsAvailable, keychain = false) {
  const c = config || {};
  const values = {
    id: id || '',
    models: c.models || '',
    context: c.context ? String(c.context) : '',
    autocompact: c.autocompact ? String(c.autocompact) : '',
    ref: '',
    api_key: '',
    limit_usd: c.limit_usd ? String(c.limit_usd) : '',
    limit_period: c.limit_period || 'monthly',
  };
  for (const key of TEXT) values[key] = c[key] || '';
  Object.assign(values, choiceValues(c));
  values.mode = c.key === 'none' ? 'No key' : c.key ? 'Keep current' : keyModes(secretsAvailable, '', keychain)[0];
  values.ref = c.key && c.key !== 'none' ? c.key : c.env ? 'env:' + c.env : '';
  return values;
}

// The editor's Model choice values: an empty limit follows the default.
function choiceValues(c) {
  const automatic = c.model === 'auto';
  const values = {
    choice: automatic ? AUTOMATIC : MODEL_CHOICES[0],
    auto_never: (c.auto_never || []).join(', '),
    auto_claude: CLAUDE_CHOICES[c.auto_claude ? 1 : 0],
  };
  for (const key of Object.keys(LIMIT_DEFAULTS)) values[key] = c[key] == null ? '' : String(c[key]);
  return automatic ? {...values, model: ''} : values;
}

// The body's Model choice fields, for a provider devbox can pick on. Automatic takes the fixed model's place.
function choiceConfig(values) {
  const out = {};
  for (const key of Object.keys(LIMIT_DEFAULTS)) if (values[key].trim()) out[key] = Number(values[key].trim());
  const never = modelIds(values.auto_never);
  if (never.length) out.auto_never = never;
  if (values.auto_claude === CLAUDE_CHOICES[1]) out.auto_claude = true;
  if (isAutomatic(values)) out.model = 'auto';
  return out;
}

const modelIds = (text) => text.split(/[\s,]+/).filter(Boolean);

// What a preset starts the editor with when adding.
export function fromPreset(id, presets, secretsAvailable, taken = [], keychain = false) {
  const preset = presets[id] || {};
  let ident = id === 'generic' ? '' : id;
  for (let n = 2; ident && taken.includes(ident); n += 1) ident = `${id}-${n}`;
  return editorValues(ident, preset, secretsAvailable, keychain);
}

// A typed reference: a bare variable name means env:NAME.
export function normalizeRef(text) {
  const ref = (text || '').trim();
  return /^[A-Za-z_][A-Za-z0-9_]*$/.test(ref) && ref !== 'none' ? 'env:' + ref : ref;
}

// The PUT body from the editor's values: blanks dropped, the key as its mode says. CURRENT is the saved
// reference, kept by Keep current. A pasted key goes as api_key (with api_key_store for the Keychain) and the server swaps it for a reference.
export function configFrom(values, current, baseVersion) {
  const body = {base_version: baseVersion};
  for (const key of TEXT) if ((values[key] || '').trim()) body[key] = values[key].trim();
  if (values.models) body.models = values.models;
  if ((values.context || '').trim()) body.context = Number(values.context.trim());
  if ((values.autocompact || '').trim()) body.autocompact = values.autocompact.trim();
  if (canLimit(values) && values.limit_usd.trim())
    Object.assign(body, {limit_usd: Number(values.limit_usd.trim()), limit_period: values.limit_period});
  if (canChoose(values)) Object.assign(body, choiceConfig(values));
  if (values.mode === 'Keep current' && current) body.key = current;
  if (values.mode === 'Reference') body.key = normalizeRef(values.ref);
  if (values.mode === 'No key') body.key = 'none';
  if (PASTE_MODES.includes(values.mode)) body.api_key = values.api_key.trim();
  if (values.mode === 'Save to Keychain') body.api_key_store = 'keychain';
  return body;
}

// Why the editor can't save yet, or ''. The server checks everything again.
export function problem(values, adding, taken) {
  const id = values.id.trim();
  if (adding && !/^[a-z0-9][a-z0-9_-]{0,63}$/.test(id)) return 'The id is lowercase letters, digits, - and _.';
  if (adding && taken.includes(id)) return `${id} already exists; edit it instead, or choose another id.`;
  if (!values.anthropic_url.trim() && !values.responses_url.trim()) return 'Give at least one URL.';
  if (PASTE_MODES.includes(values.mode) && !values.api_key.trim()) return 'Paste the key, or pick another key option.';
  if (values.context.trim() && !/^[1-9][0-9]*$/.test(values.context.trim()))
    return 'Context is a whole number of tokens.';
  const badAutocompact = autocompactProblem(values.autocompact);
  if (badAutocompact) return badAutocompact;
  if (canLimit(values) && values.limit_usd.trim() && !amount(values.limit_usd))
    return 'The spending limit is an amount in USD above 0, such as 15.';
  return canChoose(values) ? choiceProblem(values) : '';
}

function choiceProblem(values) {
  const {auto_max_cost: cost, auto_min_score: score, auto_min_gain: gain} = values;
  if (cost.trim() && !amount(cost)) return 'The highest cost per ticket is an amount in USD above 0, such as 0.50.';
  if (score.trim() && !points(score)) return 'The lowest score is a number, 0 or more.';
  if (gain.trim() && !points(gain)) return 'How much better a dearer model must be is a number of points, 0 or more.';
  return '';
}

// Same forms as devbox.usage.parse_autocompact: empty, off or auto, or 100k to 1M with a k or m suffix.
function autocompactProblem(text) {
  const value = (text || '').trim().toLowerCase();
  if (!value || value === 'off' || value === 'auto') return '';
  const scale = value.endsWith('m') ? 1000000 : value.endsWith('k') ? 1000 : 1;
  const digits = scale > 1 ? value.slice(0, -1) : value;
  const count = /^[0-9]+$/.test(digits) ? Number(digits) * scale : 0;
  if (count >= 100000 && count <= 1000000) return '';
  return 'Auto-compact is off, or tokens from 100k to 1M, like 500k.';
}

const points = (text) => /^[0-9]*\.?[0-9]+$/.test(text.trim());
const amount = (text) => /^[0-9]*\.?[0-9]+$/.test(text.trim()) && Number(text.trim()) > 0;
