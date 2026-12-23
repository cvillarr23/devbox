import {html} from '../base/html.js';
import {useState, useEffect} from 'preact/hooks';
import {Button} from '../base/button.js';
import {Modal, Overlay} from '../containers/overlay.js';
import {Field, Input, Select} from '../base/fields.js';
import {Empty} from '../base/states.js';

const api = (path, options) => fetch(path, options).then(async (r) => {
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || 'Request failed');
  return data;
});
const open = (url) => window.open(url, '_blank', 'noopener');

// The New session dialog both pages share; it opens the new session's view in a tab.
export function NewSessionModal({onClose, onCreated}) {
  const [envs, setEnvs] = useState([]);
  const [form, setForm] = useState({name: '', environment: '', cwd: ''});
  const [error, setError] = useState('');
  const set = (key) => (value) => setForm((f) => ({...f, [key]: value}));
  useEffect(() => {
    api('/api/environments').then((items) => {
      setEnvs(items);
      const first = items.find((i) => i.default) || items[0];
      if (first) setForm((f) => ({...f, environment: first.name}));
    }).catch(() => {});
  }, []);
  const create = async (e) => {
    e.preventDefault();
    if (!form.name.trim()) return;
    const body = {name: form.name.trim(), environment: form.environment, ...(form.cwd.trim() && {cwd: form.cwd.trim()})};
    try {
      const s = await api('/api/sessions', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
      open(`/view/${encodeURIComponent(s.name)}`);
      onCreated();
    } catch (err) { setError(err.message); }
  };
  return html`<${Overlay} onClose=${onClose}><form onSubmit=${create}><${Modal} title="New session" sub="Starts an agent in a fresh session." onClose=${onClose}
    footer=${html`<${Button} variant="ghost" onClick=${onClose}>Cancel<//><${Button} variant="primary" type="submit">Create<//>`}>
    <${Field} id="new-name" label="Name"><${Input} id="new-name" value=${form.name} onInput=${set('name')} placeholder="acme-web-fix"/><//>
    <${Field} id="new-environment" label="Environment"><${Select} id="new-environment" value=${form.environment} options=${envs.map((e) => ({value: e.name, label: `${e.name} (${e.type})`}))} onChange=${set('environment')}/><//>
    <${Field} id="new-cwd" label="Working directory" hint="Optional, such as /workspace/project"><${Input} id="new-cwd" value=${form.cwd} onInput=${set('cwd')}/><//>
    ${error && html`<${Empty} err title=${error}/>`}<//></form><//>`;
}
