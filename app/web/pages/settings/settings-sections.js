// Settings sections that are more than registry fields: Updates, Environments, GitHub, Security, About.
// Each is a component; text from the server goes through htm, which escapes it.
import {html, useState, useEffect, useRef, Button, Badge, Field, Input, Textarea, Select, Switch, Cmd, List, Row, Modal, Overlay, Empty, usePoll} from 'devbox/ui';
import {api} from './settings-api.js';
import {UpdateBanner} from '../../ui/app/update-banner.js';
import {describe as describeUpdate} from '../../ui/app/update-model.js';
import {copyText} from '../../ui/base/cmd.js';

const {rows: updateRows} = window.devboxSettingsUpdates;
const {rows: envRows, configFrom, testLines, nameTaken, providerOptions, FIELDS, HINTS, PREFS} = window.devboxSettingsEnvironments;
const {view: telemetryView} = window.devboxSettingsTelemetry;
const {rows: githubRows, loginNote, envNote, canPush} = window.devboxSettingsGithub;

export function Pairs({pairs}) {
  return html`<${List}>${pairs.map(([name, value]) => html`<${Row} key=${name} title=${String(value)} meta=${name}/>`)}<//>`;
}

// A yes/no question in a modal; resolves through the two callbacks.
export function Confirm({title, children, confirm, danger, onYes, onNo}) {
  return html`<${Overlay} onClose=${onNo}><${Modal} title=${title} onClose=${onNo}
    footer=${html`<${Button} onClick=${onNo}>Cancel<//><${Button} variant=${danger ? 'danger' : 'primary'} onClick=${onYes}>${confirm}<//>`}>${children}<//><//>`;
}

export function Status({status}) {
  return status ? html`<div role="status" class=${'dx-note ' + (status.err ? 'err' : 'ok')}>${status.text}</div>` : null;
}

export function UpdatesSection() {
  const [state, setState] = useState(null);
  const [error, setError] = useState('');
  const load = (refresh) => api('/api/updates' + (refresh ? '?refresh=1' : '')).then(setState, (e) => setError(e.message));
  useEffect(() => { load(false); }, []);
  const check = (refresh) => { setError(''); load(refresh); };
  if (!state) return error ? html`<${Empty} err title=${error} action=${html`<${Button} size="sm" onClick=${() => check(false)}>Retry<//>`}/>` : html`<${Empty} title="Loading…"/>`;
  return html`${error && html`<${Empty} err title=${error}/>`}<${Pairs} pairs=${updateRows(state)}/><div><${Button} onClick=${() => check(true)}>Check now<//></div><${UpdateBanner} d=${describeUpdate(state)}/>`;
}

// The Send switch. It reads and writes /api/telemetry/consent, not a registry setting; an env value, DO_NOT_TRACK
// or a config lock decides instead and shows as "Set by ...".
export function TelemetrySection() {
  const [consent, setConsent] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  // Loads and writes share one counter, so a load that was in flight never lands after a newer answer.
  const ticket = useRef(0);
  const load = () => {
    const mine = ++ticket.current;
    return api('/api/telemetry/consent').then((c) => { if (mine === ticket.current) { setConsent(c); setError(''); } },
      (e) => { if (mine === ticket.current) setError(e.message); });
  };
  useEffect(() => { load(); return () => { ++ticket.current; }; }, []);
  const send = async (enabled) => {
    const mine = ++ticket.current;
    setBusy(true); setError('');
    try {
      const c = await api('/api/telemetry/consent', 'POST', {enabled});
      if (mine === ticket.current) setConsent(c);
    } catch (e) { if (mine === ticket.current) setError(e.message); } finally { setBusy(false); }
  };
  if (!consent) return error ? html`<${Empty} err title=${error} action=${html`<${Button} size="sm" onClick=${load}>Retry<//>`}/>` : html`<${Empty} title="Loading…"/>`;
  const shown = telemetryView(consent);
  return html`${error && html`<${Empty} err title=${error}/>`}<${Field} id="f-telemetry-send" label="Send anonymous usage data" hint=${shown.note}><${Switch} id="f-telemetry-send" label="Send anonymous usage data" checked=${shown.checked} disabled=${shown.disabled || busy} onChange=${send}/><//>`;
}

// The one-time code of a pending GitHub login and where to enter it.
function DeviceCode({login}) {
  return html`<div class="dx-actions"><span class="dx-note">Enter this code at <a href=${login.verification_uri} target="_blank" rel="noopener noreferrer">${login.verification_uri}</a></span><${Cmd} text=${login.user_code} label="Copy code"/></div>`;
}

// The gateway's gh login. The gateway runs gh's device flow; the browser only sees the one-time code,
// the URL to enter it at and a status, never the token.
export function GitHubSection() {
  const [state, setState] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState(false);
  // Loads and writes share one counter, so a status that was in flight never lands after a newer answer.
  const ticket = useRef(0);
  const load = () => {
    const mine = ++ticket.current;
    return api('/api/github').then((s) => { if (mine === ticket.current) { setState(s); setError(''); } },
      (e) => { if (mine === ticket.current) setError(e.message); });
  };
  const login = (state && state.login) || {state: 'idle'};
  const pending = login.state === 'pending';
  usePoll(load, pending ? 3000 : 60000);
  const start = async () => {
    // Open the tab inside the click so popup blockers allow it, then point it at the verification URL.
    const tab = window.open('', '_blank');
    setBusy(true); setError('');
    try {
      const progress = await api('/api/github/login', 'POST', {});
      ++ticket.current;
      setState((s) => ({...s, login: progress}));
      copyText(progress.user_code);
      if (tab) { tab.opener = null; tab.location = progress.verification_uri; }
    } catch (e) { if (tab) tab.close(); setError(e.message); } finally { setBusy(false); }
  };
  const push = async () => {
    setBusy(true); setError('');
    try { const t = await api('/api/github/push', 'POST', {}); ++ticket.current; setState((s) => ({...s, ...t})); }
    catch (e) { setError(e.message); } finally { setBusy(false); }
  };
  const logout = async () => {
    setAsking(false); setBusy(true); setError('');
    try { const s = await api('/api/github/logout', 'POST', {}); ++ticket.current; setState(s); }
    catch (e) { setError(e.message); } finally { setBusy(false); }
  };
  if (!state) return error ? html`<${Empty} err title=${error} action=${html`<${Button} size="sm" onClick=${load}>Retry<//>`}/>` : html`<${Empty} title="Loading…"/>`;
  const locked = Boolean(state.env_token);
  const problem = error || state.error;
  return html`<${Pairs} pairs=${githubRows(state)}/>
    ${pending && html`<${DeviceCode} login=${login}/>`}
    <div class="dx-actions">
      <${Button} variant=${state.logged_in ? '' : 'primary'} loading=${busy} disabled=${locked || pending} onClick=${start}>${state.logged_in ? 'Log in again' : 'Log in to GitHub'}<//>
      ${canPush(state) && html`<${Button} loading=${busy} onClick=${push}>Copy login to ${state.target.environment}<//>`}
      ${state.logged_in && html`<${Button} variant="danger" disabled=${locked || busy} onClick=${() => setAsking(true)}>Log out<//>`}
      ${problem && html`<${Button} variant="ghost" onClick=${load}>Check again<//>`}</div>
    ${locked && html`<p class="dx-note">${envNote(state)}</p>`}
    <${Status} status=${problem ? {text: problem, err: true} : loginNote(login)}/>
    ${asking && html`<${Confirm} title="Log out of GitHub?" confirm="Log out" danger onYes=${logout} onNo=${() => setAsking(false)}>gh on the gateway${state.target ? ' and on ' + state.target.environment : ''} forgets its github.com accounts. The PR watcher and wait-ci stop working until you log in again. The token itself stays valid until you revoke it on github.com.<//>`}`;
}

export function SecuritySection({about}) {
  const [asking, setAsking] = useState(false);
  const [status, setStatus] = useState(null);
  const rotate = async () => {
    setAsking(false);
    try { await api('/api/settings/rotate-token', 'POST', {}); setStatus({text: 'Token rotated. This browser stays signed in.'}); }
    catch (e) { setStatus({text: e.message, err: true}); }
  };
  return html`<${Pairs} pairs=${[['Auth mode', about.auth_mode], ['User actions', about.user_actions], ['Token-only listener', about.token_port ? 'on' : 'off']]}/>
    ${about.token_login && html`<div><${Button} variant="danger" onClick=${() => setAsking(true)}>Rotate access token<//></div>`}<${Status} status=${status}/>
    ${asking && html`<${Confirm} title="Rotate the access token?" confirm="Rotate" danger onYes=${rotate} onNo=${() => setAsking(false)}>Every other signed-in browser and device has to sign in again with the new token from the token file.<//>`}`;
}

export function AboutSection({about}) {
  const [output, setOutput] = useState(null);
  const [busy, setBusy] = useState(false);
  const run = async () => {
    setBusy(true);
    try { setOutput(JSON.stringify(await api('/api/doctor'), null, 2)); } catch (e) { setOutput(e.message); }
    setBusy(false);
  };
  return html`<${Pairs} pairs=${[['Version', about.version], ['Install', about.install], ['Log', about.logs]]}/>
    <div><${Button} loading=${busy} onClick=${run}>Run doctor<//></div>${output !== null && html`<pre class="dx-out">${output}</pre>`}`;
}

// One environment: what it is, where it comes from, and its actions with one output area.
function EnvItem({env, files, onEdit, onListing}) {
  const [status, setStatus] = useState(null);
  const [output, setOutput] = useState('');
  const [asking, setAsking] = useState(null);
  const path = `/api/environments/${encodeURIComponent(env.name)}`;
  const busy = useRef(false);
  // One action at a time per environment: a second click while one runs is ignored.
  const run = async (label, fn) => {
    if (busy.current) return;
    busy.current = true;
    setStatus({text: label + '...'});
    try { await fn(); setStatus(null); } catch (e) { setStatus({text: label + ': ' + e.message, err: true}); }
    busy.current = false;
  };
  const bootstrap = () => run('Bootstrap', async () => setOutput((await api(path + '/bootstrap', 'POST', {})).message || 'Bootstrapped.'));
  const remove = () => run('Remove', async () => onListing(await api(path, 'DELETE')));
  const details = envRows(env);
  const dashboard = env.source === 'dashboard';
  return html`<div data-env=${env.name}><${Row} title=${env.name}
    meta=${html`<${Badge}>${env.type}<//> <${Badge} tone=${dashboard ? 'accent' : ''}>${env.source}<//>${env.default && html` <${Badge}>default<//>`}${env.shadows && html` <${Badge}>replaces the file's entry<//>`}`}/>
    ${details.length > 0 && html`<${Pairs} pairs=${details}/>`}
    ${env.type !== 'local' && !dashboard && html`<div class="dx-note">From ${files.base || 'the environments file'}; edit it there, or Copy to edit to save a replacement in the dashboard's file.</div>`}
    <div class="dx-actions">
      ${env.type !== 'local' && html`<${Button} size="sm" onClick=${() => run('Test', async () => setOutput(testLines(await api(path + '/test', 'POST', {}))))}>Test<//>
        <${Button} size="sm" onClick=${() => setAsking('bootstrap')}>Bootstrap<//>`}
      <${Button} size="sm" onClick=${() => run('Doctor', async () => setOutput(JSON.stringify(await api(path + '/doctor'), null, 2)))}>Doctor<//>
      ${env.type === 'local' ? html`<${Button} size="sm" onClick=${() => onEdit(env)}>Edit<//>`
        : dashboard ? html`<${Button} size="sm" onClick=${() => onEdit(env)}>Edit<//><${Button} size="sm" variant="danger" onClick=${() => setAsking('remove')}>Remove<//>`
        : html`<${Button} size="sm" onClick=${() => onEdit(env)}>Copy to edit<//>`}
    </div><${Status} status=${status}/>${output && html`<pre class="dx-out">${output}</pre>`}
    ${asking === 'bootstrap' && html`<${Confirm} title=${'Bootstrap ' + env.name + '?'} confirm="Bootstrap" onYes=${() => { setAsking(null); bootstrap(); }} onNo=${() => setAsking(null)}>It installs the devbox helper, agent hooks and MCP server in your home directory on the target.<//>`}
    ${asking === 'remove' && html`<${Confirm} title=${'Remove ' + env.name + '?'} confirm="Remove" danger onYes=${() => { setAsking(null); remove(); }} onNo=${() => setAsking(null)}>${env.shadows ? "The entry in the environments file takes its place again." : 'This environment is removed from the dashboard.'}<//>`}</div>`;
}

const PREF_OPTIONS = [{value: '', label: 'Gateway default'}, {value: 'on', label: 'On'}, {value: 'off', label: 'Off'}];
const prefOf = (c, key) => (typeof c[key] === 'boolean' ? (c[key] ? 'on' : 'off') : '');

// The add/edit form. NAME is fixed when editing; Copy to edit keeps the name so the copy replaces the file's entry.
// The built-in local environment shows only its default provider.
function EnvEditor({env, listing, providers, onSaved, onCancel}) {
  const c = env ? env.config : {type: 'ssh'};
  const [values, setValues] = useState(() => ({name: env ? env.name : '', type: c.type, path: (c.path || []).join('\n'),
    auto_bootstrap: !!c.auto_bootstrap, ...Object.fromEntries(Object.values(FIELDS).flat().map((k) => [k, c[k] || ''])),
    ...Object.fromEntries(PREFS.map(([k]) => [k, prefOf(c, k)])), default_provider: c.default_provider || ''}));
  const [status, setStatus] = useState(null);
  const set = (key) => (value) => setValues((v) => ({...v, [key]: value}));
  const submit = async (event) => {
    event.preventDefault();
    const target = values.name.trim();
    if (!env && nameTaken(listing, target)) return setStatus({text: `${target} already exists; edit it instead, or choose another name.`, err: true});
    try { onSaved(await api(`/api/environments/${encodeURIComponent(target)}${env ? '' : '?create=1'}`, 'PUT', configFrom(values)), target); }
    catch (e) { setStatus({text: e.message, err: true}); }
  };
  const text = (key, label, hint) => html`<${Field} id=${'env-' + key} label=${label} hint=${hint}><${Input} id=${'env-' + key} value=${values[key]} onInput=${set(key)}/><//>`;
  const provider = html`<${Field} id="env-provider" label="Default provider" hint="What new sessions here use unless the spawn picks another"><${Select} id="env-provider" value=${values.default_provider} options=${providerOptions(providers, values.default_provider)} onChange=${set('default_provider')}/><//>`;
  const actions = html`<div class="dx-actions"><${Button} variant="primary" type="submit">Save<//><${Button} onClick=${onCancel}>Cancel<//></div><${Status} status=${status}/>`;
  if (values.type === 'local') return html`<form onSubmit=${submit}><h3>Edit ${env.name}</h3>${provider}${actions}</form>`;
  return html`<form onSubmit=${submit}><h3>${env ? 'Edit ' + env.name : 'Add an environment'}</h3>
    <${Field} id="env-name" label="Name" hint="Letters, digits, - and _"><${Input} id="env-name" value=${values.name} disabled=${!!env} onInput=${set('name')}/><//>
    <${Field} id="env-type" label="Type"><${Select} id="env-type" value=${values.type} disabled=${!!env} options=${['ssh', 'kubernetes']} onChange=${set('type')}/><//>
    ${FIELDS[values.type].map((key) => html`<div key=${key}>${text(key, key, HINTS[key])}</div>`)}
    <${Field} id="env-path" label="path" hint="Directories put ahead of PATH on the target, one per line (e.g. /opt/homebrew/bin on a Mac)"><${Textarea} id="env-path" rows=${2} value=${values.path} onInput=${set('path')}/><//>
    <${Field} id="env-auto" label="auto_bootstrap" hint="Reinstall the helper when it is another release. It writes agent hooks into your home on the target."><${Switch} id="env-auto" label="auto_bootstrap" checked=${values.auto_bootstrap} onChange=${set('auto_bootstrap')}/><//>
    ${PREFS.map(([key, label]) => html`<${Field} key=${key} id=${'env-' + key} label=${label} hint="Set when this target is bootstrapped"><${Select} id=${'env-' + key} value=${values[key]} options=${PREF_OPTIONS} onChange=${set(key)}/><//>`)}
    ${provider}${actions}</form>`;
}

export function EnvironmentsSection() {
  const [listing, setListing] = useState(null);
  const [files, setFiles] = useState({});
  const [editing, setEditing] = useState(undefined);  // undefined: closed, null: adding, env: editing
  const [error, setError] = useState('');
  const [providers, setProviders] = useState([]);
  useEffect(() => {
    Promise.all([api('/api/settings/about').catch(() => ({})), api('/api/environments')])
      .then(([about, list]) => { setFiles({base: about.environments_file, local: about.environments_local_file}); setListing(list); }, (e) => setError(e.message));
  }, []);
  // Read when the editor opens, so a provider added below a moment ago is a choice; an answer for an editor since closed is dropped.
  useEffect(() => {
    if (editing === undefined) return undefined;
    let live = true;
    api('/api/providers').then((r) => live && setProviders(r.providers.filter((p) => !p.error)), () => {});
    return () => { live = false; };
  }, [editing]);
  if (error) return html`<${Empty} err title=${error}/>`;
  if (!listing) return html`<${Empty} title="Loading…"/>`;
  const where = files.local ? `Added and edited environments are saved in ${files.local}.` : '';
  // A saved remote target runs Test, its first action; the local environment has nothing to test.
  const saved = (next, name) => { setListing(next); setEditing(undefined); if (name !== 'local') setTimeout(() => document.querySelector(`[data-env="${CSS.escape(name)}"] button`)?.click(), 0); };
  return html`<p class="dx-note">Targets new sessions can run on. ${where} Changes apply to new sessions at once; running sessions keep their connection.</p>
    <${List}>${listing.map((env) => html`<${EnvItem} key=${env.name} env=${env} files=${files} onEdit=${setEditing} onListing=${setListing}/>`)}<//>
    ${editing === undefined ? html`<div><${Button} onClick=${() => setEditing(null)}>Add environment<//></div>`
      : html`<${EnvEditor} key=${editing ? 'edit:' + editing.name : 'add'} env=${editing} listing=${listing} providers=${providers} onSaved=${saved} onCancel=${() => setEditing(undefined)}/>`}`;
}
