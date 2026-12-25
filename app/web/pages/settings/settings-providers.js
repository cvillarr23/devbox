// Settings > Providers: named model providers a session can use instead of the Claude plan or Codex login.
// The page sees key references and whether they resolve, never a key; a pasted key goes to the server
// once and comes back as a reference. Text from the server goes through htm, which escapes it.
import {html, useState, useEffect, useRef, Button, Badge, Field, Input, Select, Seg, List, Row, Empty} from 'devbox/ui';
import {api} from './settings-api.js';
import {Confirm, Pairs, Status} from './settings-sections.js';
import {BUILT_IN, MODEL_SOURCES, keyBadge, rows, presetOptions, keyModes, editorValues, fromPreset, configFrom, problem} from './settings-providers-model.js';

const RELOADED = 'Providers changed in another tab or file since this page loaded. The list is reloaded; check it and try again.';

function ProviderItem({row, onEdit, onRemove}) {
  const [asking, setAsking] = useState(false);
  const [tone, text, detail] = keyBadge(row);
  const dashboard = row.source === 'dashboard';
  return html`<div data-provider=${row.id}><${Row} title=${(row.config || {}).label || row.id}
    meta=${html`<${Badge} tone=${tone}>${text}<//> <${Badge}>${row.id}<//> <${Badge} tone=${dashboard ? 'accent' : ''}>${row.source}<//>${row.shadows && html` <${Badge}>replaces the file's entry<//>`}`}/>
    ${detail && html`<div class=${'dx-note' + (tone === 'bad' ? ' err' : '')}>${detail}</div>`}
    <${Pairs} pairs=${rows(row)}/>
    <div class="dx-actions"><${Button} size="sm" onClick=${() => onEdit(row)}>${dashboard ? 'Edit' : 'Copy to edit'}<//>
      ${dashboard && html`<${Button} size="sm" variant="danger" onClick=${() => setAsking(true)}>Remove<//>`}</div>
    ${asking && html`<${Confirm} title=${'Remove ' + row.id + '?'} confirm="Remove" danger onYes=${() => { setAsking(false); onRemove(row); }} onNo=${() => setAsking(false)}>${row.shadows ? "The entry in config.toml takes its place again." : 'Sessions can no longer pick it. A key saved to your OpenBao or Vault path stays there.'}<//>`}</div>`;
}

// The key part of the editor: keep the saved reference, paste a key, type a reference, or none.
function KeyFields({values, set, modes, current, secrets}) {
  const where = `secret/users/<you>/devbox/providers/${values.id.trim() || '<id>'}`;
  return html`<${Field} id="prov-mode" label="Key"><${Seg} id="prov-mode" label="Key" options=${modes} value=${values.mode} onChange=${set('mode')}/><//>
    ${values.mode === 'Keep current' && html`<p class="dx-note">Keeps <code>${current}</code>.</p>`}
    ${values.mode === 'Paste key' && html`<${Field} id="prov-key" label="API key" hint=${`Saved to your ${secrets.label} path ${where}; devbox keeps only the reference.`}>
      <${Input} id="prov-key" type="password" autocomplete="off" spellcheck="false" value=${values.api_key} onInput=${set('api_key')}/><//>`}
    ${values.mode === 'Reference' && html`<${Field} id="prov-ref" label="Key reference" hint="env:VAR from the gateway's environment (a bare VAR works too), or bao:path#field">
      <${Input} id="prov-ref" autocomplete="off" spellcheck="false" value=${values.ref} placeholder="env:OPENROUTER_API_KEY" onInput=${set('ref')}/><//>`}
    ${values.mode === 'No key' && html`<p class="dx-note">For a server that takes no key, such as Ollama on your own machine.</p>`}`;
}

// The add/edit form. ROW is the provider being edited; PRESET is the one Add starts from.
function ProviderEditor({row, preset, listing, onSave, onCancel}) {
  const adding = !row;
  const taken = listing.providers.map((r) => r.id);
  const current = row ? (row.config || {}).key || '' : '';
  const [values, setValues] = useState(() => (row ? editorValues(row.id, row.config, listing.secrets.available)
    : fromPreset(preset, listing.presets, listing.secrets.available, taken)));
  const [status, setStatus] = useState(null);
  const [busy, setBusy] = useState(false);
  const set = (key) => (value) => setValues((v) => ({...v, [key]: value}));
  const submit = async (event) => {
    event.preventDefault();
    const why = problem(values, adding, taken);
    if (why) return setStatus({text: why, err: true});
    setBusy(true);
    setStatus(null);
    try { await onSave(values.id.trim(), configFrom(values, current, listing.version), adding); }
    catch (e) { setStatus({text: e.message, err: true}); setBusy(false); }
  };
  const text = (key, label, hint) => html`<${Field} id=${'prov-' + key} label=${label} hint=${hint}><${Input} id=${'prov-' + key} value=${values[key]} onInput=${set(key)}/><//>`;
  return html`<form onSubmit=${submit}><h3>${row ? 'Edit ' + row.id : 'Add ' + (listing.presets[preset] || {}).label}</h3>
    <${Field} id="prov-id" label="Id" hint="Lowercase letters, digits, - and _; environments and sessions name the provider by it"><${Input} id="prov-id" value=${values.id} disabled=${!!row} onInput=${set('id')}/><//>
    ${text('label', 'Label', 'The name shown when picking a provider')}
    ${text('anthropic_url', 'Claude Code URL', 'Anthropic Messages API base URL; empty if Claude Code cannot use this provider')}
    ${text('responses_url', 'Codex URL', 'OpenAI Responses API base URL; empty if Codex cannot use this provider')}
    <${KeyFields} values=${values} set=${set} modes=${keyModes(listing.secrets.available, current)} current=${current} secrets=${listing.secrets}/>
    <${Field} id="prov-models" label="Model list"><${Select} id="prov-models" value=${values.models} options=${MODEL_SOURCES} onChange=${set('models')}/><//>
    ${text('model', 'Model', 'The model sessions start with')}
    ${text('small_model', 'Small model', 'For quick background work; empty uses Model')}
    ${text('context', 'Context window', 'Tokens; empty leaves it to the agent')}
    <div class="dx-actions"><${Button} variant="primary" type="submit" loading=${busy}>Save<//><${Button} onClick=${onCancel}>Cancel<//></div><${Status} status=${status}/></form>`;
}

export function ProvidersSection() {
  const [listing, setListing] = useState(null);
  const [error, setError] = useState('');
  const [editing, setEditing] = useState(undefined);  // undefined: closed, {preset}: adding, {row}: editing
  const [preset, setPreset] = useState('opencode-go');
  const [status, setStatus] = useState(null);
  const ticket = useRef(0);
  // Loads and writes share one ticket, so an answer that arrives after a newer request is dropped.
  const latest = async (request) => {
    const mine = ++ticket.current;
    const data = await request;
    if (mine === ticket.current) { setListing(data); setError(''); }
    return data;
  };
  const load = () => latest(api('/api/providers')).catch((e) => setError(e.message));
  useEffect(() => { load(); }, []);
  // A stale base_version (409) reloads the list, so the next try builds on what is there now.
  const write = async (path, method, body) => {
    try { return await latest(api(path, method, body)); }
    catch (e) { if (e.status !== 409 || !e.data.version) throw e; await load(); throw new Error(RELOADED); }
  };
  const save = async (id, body, adding) => {
    await write(`/api/providers/${encodeURIComponent(id)}${adding ? '?create=1' : ''}`, 'PUT', body);
    setEditing(undefined);
    setStatus({text: `Saved ${id}.`});
  };
  const remove = (row) => write(`/api/providers/${encodeURIComponent(row.id)}?base_version=${listing.version}`, 'DELETE')
    .then(() => setStatus({text: `Removed ${row.id}.`}), (e) => setStatus({text: `Remove ${row.id}: ${e.message}`, err: true}));
  if (!listing) return error ? html`<${Empty} err title=${error} action=${html`<${Button} size="sm" onClick=${() => { setError(''); load(); }}>Retry<//>`}/>` : html`<${Empty} title="Loading…"/>`;
  const options = presetOptions(listing.presets);
  return html`<p class="dx-note">Model services a session can use instead of your Claude plan or Codex login. devbox stores a reference to each key${listing.secrets.available ? `, and a pasted key goes to your own ${listing.secrets.label} path` : ''}; the key itself is never saved here.</p>
    ${error && html`<${Empty} err title=${error} action=${html`<${Button} size="sm" onClick=${load}>Retry<//>`}/>`}
    <${List}><${Row} title=${BUILT_IN} meta=${html`<${Badge} tone="done">Default<//> <${Badge}>built in<//>`}/>
      ${listing.providers.map((row) => html`<${ProviderItem} key=${row.id} row=${row} onEdit=${(r) => { setStatus(null); setEditing({row: r}); }} onRemove=${remove}/>`)}<//>
    <${Status} status=${status}/>
    ${editing === undefined ? html`<div class="dx-actions"><${Select} id="prov-preset" label="Provider to add" value=${preset} options=${options} onChange=${setPreset}/>
        <${Button} onClick=${() => { setStatus(null); setEditing({preset}); }}>Add provider<//><${Button} size="sm" onClick=${load}>Check keys<//></div>`
      : html`<${ProviderEditor} key=${editing.row ? 'edit:' + editing.row.id : 'add:' + editing.preset} row=${editing.row} preset=${editing.preset}
          listing=${listing} onSave=${save} onCancel=${() => setEditing(undefined)}/>`}`;
}
