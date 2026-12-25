import {html} from '../base/html.js';
import {useState, useEffect} from 'preact/hooks';
import {Button} from '../base/button.js';
import {Modal, Overlay} from '../containers/overlay.js';
import {Field, Input, Select, Seg} from '../base/fields.js';
import {Empty} from '../base/states.js';
import {ProviderFields, useSpawnChoices} from './provider-fields.js';
import * as P from './provider-model.js';

const api = (path, options) => fetch(path, options).then(async (r) => {
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || 'Request failed');
  return data;
});
const open = (url) => window.open(url, '_blank', 'noopener');
const AGENT_LABELS = Object.keys(P.AGENTS);
const agentLabel = (agent) => AGENT_LABELS.find((k) => P.AGENTS[k] === agent);

// The New session dialog both pages share. It opens a shell, or starts Claude Code or Codex on the
// plan or a model provider, then opens the new session's view in a tab.
export function NewSessionModal({onClose, onCreated}) {
  const {envs, providers, error: loadError} = useSpawnChoices();
  const [form, setForm] = useState({name: '', environment: '', agent: 'claude', provider: P.PLAN, model: '', effort: '', cwd: ''});
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const env = (envs || []).find((e) => e.name === form.environment);
  // Choosing the agent or environment picks that environment's default provider again, and clears the model.
  const repick = (f) => ({...f, provider: P.defaultProvider(f.agent, (envs || []).find((e) => e.name === f.environment), providers), model: '', effort: ''});
  const set = (key) => (value) => setForm((f) => (key === 'agent' || key === 'environment' ? repick({...f, [key]: value})
    : key === 'provider' ? {...f, provider: value, model: '', effort: ''} : {...f, [key]: value}));
  useEffect(() => {
    if (!envs || form.environment) return;
    const first = envs.find((i) => i.default) || envs[0];
    if (first) setForm((f) => repick({...f, environment: first.name}));
  }, [envs]);
  useEffect(() => { if (envs && form.environment) setForm(repick); }, [providers]);
  const create = async (e) => {
    e.preventDefault();
    setError('');
    let request;
    try { request = P.sessionRequest(form); } catch (err) { setError(err.message); return; }
    setBusy(true);
    try {
      const s = await api(request.path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(request.body)});
      open(`/view/${encodeURIComponent(s.name)}`);
      onCreated();
    } catch (err) { setError(err.message); } finally { setBusy(false); }
  };
  return html`<${Overlay} onClose=${onClose}><form onSubmit=${create}><${Modal} title="New session" sub=${P.sessionSubtitle(form.agent)} onClose=${onClose}
    footer=${html`<${Button} variant="ghost" onClick=${onClose}>Cancel<//><${Button} variant="primary" type="submit" loading=${busy} disabled=${busy}>Create<//>`}>
    <${Field} id="new-name" label="Name"><${Input} id="new-name" value=${form.name} onInput=${set('name')} placeholder="acme-web-fix"/><//>
    <${Field} id="new-environment" label="Environment"><${Select} id="new-environment" value=${form.environment} options=${(envs || []).map((e) => ({value: e.name, label: `${e.name} (${e.type})`}))} onChange=${set('environment')}/><//>
    <${Field} id="new-agent" label="Agent"><${Seg} id="new-agent" label="Agent" options=${AGENT_LABELS} value=${agentLabel(form.agent)} onChange=${(l) => set('agent')(P.AGENTS[l])}/><//>
    ${form.agent && html`<${ProviderFields} id="new" agent=${form.agent} environment=${form.environment} providers=${providers} provider=${form.provider} model=${form.model}
      onProvider=${set('provider')} onModel=${set('model')} hint=${env && env.config && env.config.default_provider ? 'This environment’s default is ' + env.config.default_provider + '.' : ''}/>`}
    ${form.agent && P.effortShown(form.agent, form.provider) && html`<${Field} id="new-effort" label="Effort"><${Select} id="new-effort" value=${form.effort} options=${P.effortOptions(form.agent)} onChange=${set('effort')}/><//>`}
    <${Field} id="new-cwd" label="Working directory" hint="Optional, such as /workspace/project"><${Input} id="new-cwd" value=${form.cwd} onInput=${set('cwd')}/><//>
    ${(error || loadError) && html`<${Empty} err title=${error || loadError}/>`}<//></form><//>`;
}
