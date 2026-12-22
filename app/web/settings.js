// The Settings page: sections come from GET /api/settings, so a section added to the registry on
// the server appears here without a page change. Text from the server goes through htm, which escapes it.
import {html, render, useState, useEffect, Section, Stack, Field, Input, Select, Switch, Seg, Check, Button, Badge, TopBar, Empty, Loading, ErrorRetry} from 'devbox/ui';
import {setTheme, setDensity, theme, density} from './ui/boot.js';
import {api} from './settings-api.js';
import {Confirm, Pairs, UpdatesSection, EnvironmentsSection, SecuritySection, AboutSection} from './settings-sections.js';

const ORDER_BEFORE = ['General', 'Messages', 'Agents'];
const ORDER_AFTER = ['Environments', 'Appearance', 'Peers', 'Privacy', 'Security', 'About'];
const DEFAULT_KINDS = (choices) => choices.filter((kind) => !['update', 'done'].includes(kind));
const THEME_LABELS = {system: 'System', light: 'Light', dark: 'Dark', hc: 'High contrast', grove: 'Grove'};
const DENSITY_LABELS = {auto: 'Auto', compact: 'Compact', comfortable: 'Comfortable'};

// The picked kinds are kept here too, so two quick ticks both build on the first before it is saved.
function Kinds({setting, onSave}) {
  const initial = () => new Set(setting.value || DEFAULT_KINDS(setting.choices));
  const [picked, setPicked] = useState(initial);
  useEffect(() => setPicked(initial()), [setting.value]);
  const toggle = (kind, on) => {
    const next = setting.choices.filter((k) => (k === kind ? on : picked.has(k)));
    setPicked(new Set(next));
    onSave(next);
  };
  return html`<div class="dx-checks">${setting.choices.map((kind) => html`<label key=${kind}><${Check} label=${kind} checked=${picked.has(kind)} disabled=${setting.read_only} onChange=${(on) => toggle(kind, on)}/> ${kind}</label>`)}</div>`;
}

function Control({setting, onSave}) {
  const id = 'f-' + setting.key.replace(/\./g, '-');
  const disabled = setting.read_only;
  const [text, setText] = useState(String(setting.value ?? ''));
  useEffect(() => setText(String(setting.value ?? '')), [setting.value]);
  if (setting.type === 'bool') return html`<${Switch} id=${id} label=${setting.key} checked=${setting.value} disabled=${disabled} onChange=${onSave}/>`;
  if (setting.type === 'choice') {
    return setting.choices.length <= 4
      ? html`<${Seg} label=${setting.key} options=${setting.choices} value=${setting.value} disabled=${disabled} onChange=${onSave}/>`
      : html`<${Select} id=${id} value=${setting.value} options=${setting.choices} disabled=${disabled} onChange=${onSave}/>`;
  }
  if (setting.type === 'kinds') return html`<${Kinds} setting=${setting} onSave=${onSave}/>`;
  const commit = () => onSave(setting.type === 'int' ? Number(text) : text.trim());
  return html`<${Input} id=${id} type=${setting.type === 'int' ? 'number' : 'text'} value=${text} disabled=${disabled} onInput=${setText} onChange=${commit}/>`;
}

function SettingField({setting, onSave}) {
  const id = 'f-' + setting.key.replace(/\./g, '-');
  const note = setting.read_only ? `${setting.description} Set by the environment variable ${setting.env}; change it where it is set.` : setting.description;
  return html`<div data-key=${setting.key}><${Field} id=${id} label=${html`${setting.key} <${Badge} tone=${setting.source === 'env' ? 'waiting' : setting.source === 'default' ? '' : 'accent'}>${setting.source}<//>${setting.apply === 'restart' && html` <${Badge}>needs restart<//>`}`} hint=${note}>
    <${Control} setting=${setting} onSave=${(value) => onSave(setting.key, value)}/><//>
    ${!setting.read_only && setting.source === 'local.toml' && html`<${Button} size="sm" variant="ghost" onClick=${() => onSave(setting.key, null)}>Reset to default<//>`}</div>`;
}

function RegistrySection({section, onSave, children}) {
  return html`<${Section} title=${section.name} heading=${2}>${section.settings.map((s) => html`<${SettingField} key=${s.key} setting=${s} onSave=${onSave}/>`)}${children}<//>`;
}

// Theme and density apply live. A choice stays in this browser and wins there; the registry keeps
// the latest one as the gateway default for browsers that have not chosen.
function AppearanceSection({settings, onSave}) {
  const byKey = Object.fromEntries(settings.map((s) => [s.key, s]));
  const [current, setCurrent] = useState({theme: theme(), density: density()});
  const pick = (key, apply) => (value) => {
    apply(value);
    setCurrent((c) => ({...c, [key]: value}));
    onSave('appearance.' + key, value);
  };
  const hint = (key) => byKey['appearance.' + key]?.description;
  // Theme has five options, so it is a Select; density stays segmented.
  const themeRow = html`<${Field} id="appearance-theme" label="Theme" hint=${hint('theme')}>
    <${Select} id="appearance-theme" label="Theme" value=${current.theme} options=${Object.entries(THEME_LABELS).map(([value, label]) => ({value, label}))} onChange=${pick('theme', setTheme)}/><//>`;
  const densityRow = html`<${Field} id="appearance-density" label="Density" hint=${hint('density')}>
    <${Seg} label="Density" options=${Object.values(DENSITY_LABELS)} value=${DENSITY_LABELS[current.density]} onChange=${(label) => pick('density', setDensity)(Object.keys(DENSITY_LABELS).find((k) => DENSITY_LABELS[k] === label))}/><//>`;
  return html`<${Section} title="Appearance" heading=${2}>
    <p class="dx-note">The choice you make here applies in this browser. Browsers that have not chosen use the gateway default, which is the last choice saved here.</p>
    ${themeRow}${densityRow}<//>`;
}

function Placeholder({name, text}) {
  return html`<${Section} title=${name} heading=${2}><${Empty} title=${text}/><//>`;
}

function RestartBar({onRestart}) {
  const [asking, setAsking] = useState(false);
  const [status, setStatus] = useState('');
  const restart = async () => {
    setAsking(false);
    try { await api('/api/settings/restart', 'POST', {}); } catch (e) { return setStatus(e.message); }
    setStatus('Restarting...');
    // Reload once the gateway has gone down and is back; if it never seems to go down, after 20s.
    const started = Date.now();
    let wentDown = false;
    const poll = async () => {
      try { if ((await fetch('/healthz', {cache: 'no-store'})).ok && (wentDown || Date.now() - started > 20000)) return location.reload(); }
      catch { wentDown = true; }
      if (Date.now() - started < 120000) setTimeout(poll, 1500); else setStatus('The gateway did not come back; check its log.');
    };
    setTimeout(poll, 1500);
  };
  return html`<${Empty} title=${html`Some changes apply after the gateway restarts. <span role="status">${status}</span>`}
    action=${html`<${Button} variant="danger" onClick=${() => setAsking(true)}>Restart gateway<//>`}/>
    ${asking && html`<${Confirm} title="Restart the gateway?" confirm="Restart" danger onYes=${restart} onNo=${() => setAsking(false)}>The dashboard reconnects in a few seconds; running sessions are kept.<//>`}`;
}

function App() {
  const [sections, setSections] = useState(null);
  const [about, setAbout] = useState({});
  const [error, setError] = useState('');
  const [pending, setPending] = useState(() => new Set());
  const load = () => api('/api/settings').then((r) => { setError(''); setSections(r.sections); }, (e) => setError(e.message));
  useEffect(() => { load(); api('/api/settings/about').then(setAbout, () => {}); }, []);
  const save = async (key, value) => {
    try {
      const result = await api('/api/settings', 'PATCH', {[key]: value});
      setPending((p) => new Set([...p, ...(result.restart_required || [])]));
      setSections(result.sections);
      setError('');
    } catch (e) { setError(key + ': ' + e.message); }
  };
  const named = (name) => (sections || []).find((s) => s.name === name);
  const known = [...ORDER_BEFORE, ...ORDER_AFTER];
  const middle = (sections || []).filter((s) => !known.includes(s.name)).map((s) => s.name);
  const registry = (name) => named(name) && html`<${RegistrySection} key=${name} section=${named(name)} onSave=${save}>${name === 'Updates' && html`<${UpdatesSection}/>`}<//>`;
  return html`<${TopBar} crumb="Settings"><a href="/">Sessions</a><//>
    <main class="dx-page"><p class="dx-note">Gateway-wide settings. Each value shows where it comes from; changes are saved to <code>local.toml</code> on this machine.</p>
    ${pending.size > 0 && html`<${RestartBar}/>`}
    ${error && html`<div role="alert"><${Empty} err title=${error}/></div>`}
    ${sections ? html`<${Stack}>
      ${[...ORDER_BEFORE, ...middle].map(registry)}
      <${Section} title="Environments" heading=${2}><${EnvironmentsSection}/><//>
      <${AppearanceSection} settings=${named('Appearance').settings} onSave=${save}/>
      <${Placeholder} name="Peers" text="Pairing with other devbox gateways will be set up here once peer pairing ships."/>
      <${Placeholder} name="Privacy" text="Telemetry consent will be set here once it ships."/>
      <${Section} title="Security" heading=${2}><${SecuritySection} about=${about}/><//>
      <${Section} title="About" heading=${2}><${AboutSection} about=${about}/><//><//>` : !error && html`<${Loading} rows=${5}/>`}</main>`;
}

render(html`<${App}/>`, document.getElementById('app'));
