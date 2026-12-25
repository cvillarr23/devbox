// Settings > Providers, the pure part: what each provider row shows and the body the editor saves.
// The section itself is in settings-providers.js. A key never reaches the page: rows carry only the
// reference and whether it resolves.

export const BUILT_IN = 'Claude plan · Codex login';
export const MODEL_SOURCES = [{value: '', label: 'Type a model name'}, {value: 'openrouter', label: 'OpenRouter'},
  {value: 'opencode', label: 'OpenCode'}, {value: 'ollama', label: 'Ollama'}, {value: 'generic', label: 'GET /v1/models'}];
const TEXT = ['label', 'anthropic_url', 'responses_url', 'model', 'small_model'];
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

// [label, value] rows describing one provider; pure, for the tests.
export function rows(row) {
  const c = row.config || {};
  const out = [['anthropic_url', c.anthropic_url], ['responses_url', c.responses_url], ['key', c.key || 'not set'],
    ['model', c.model], ['small_model', c.small_model], ['context', c.context && String(c.context)]];
  return out.filter(([, value]) => value);
}

// Add provider's choices, in the order the design shows them.
export function presetOptions(presets) {
  const ids = [...PRESET_ORDER.filter((id) => presets[id]), ...Object.keys(presets).filter((id) => !PRESET_ORDER.includes(id))];
  return ids.map((id) => ({value: id, label: presets[id].label || id}));
}

// The two modes that take a pasted key.
export const PASTE_MODES = ['Paste key', 'Save to Keychain'];

// The key modes the editor offers: Paste only when OpenBao or Vault is set up, Keychain only on a native
// macOS install, Keep only when editing one that has a key.
export function keyModes(secretsAvailable, current, keychain = false) {
  return [...(current ? ['Keep current'] : []), ...(secretsAvailable ? ['Paste key'] : []),
    ...(keychain ? ['Save to Keychain'] : []), 'Reference', 'No key'];
}

// The editor's starting values for an existing provider, or for a preset when adding.
export function editorValues(id, config, secretsAvailable, keychain = false) {
  const c = config || {};
  const values = {id: id || '', models: c.models || '', context: c.context ? String(c.context) : '', ref: '', api_key: ''};
  for (const key of TEXT) values[key] = c[key] || '';
  values.mode = c.key === 'none' ? 'No key' : c.key ? 'Keep current' : keyModes(secretsAvailable, '', keychain)[0];
  values.ref = c.key && c.key !== 'none' ? c.key : c.env ? 'env:' + c.env : '';
  return values;
}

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
  if (values.context.trim() && !/^[1-9][0-9]*$/.test(values.context.trim())) return 'Context is a whole number of tokens.';
  return '';
}
