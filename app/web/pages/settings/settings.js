// The Settings page: sections come from GET /api/settings, so a section added to the registry on
// the server appears here without a page change. Text from the server goes through htm, which escapes it.
import {html, render, useState, useEffect, useRef, Section, Stack, Field, Input, Select, Switch, Seg, Check, Button, Badge, TopBar, Empty, Loading, ErrorRetry} from 'devbox/ui';
import {appearance, resolved, setAppearance, setDensity, density} from '../../ui/theme/boot.js';
import {THEMES, themeOf, canFollow, themeText, themeHint, modeHint, followHint} from '../../ui/theme/theme-model.js';
import {api} from './settings-api.js';
import {mountChrome} from '../../ui/app/attention-feed.js';
import {REASONS_BY_LEVEL, LEVELS, LEVEL_LABEL, parseLevels, withLevel} from '../../ui/session/attention-model.js';
import {Confirm, Pairs, UpdatesSection, EnvironmentsSection, GitHubSection, SecuritySection, AboutSection, TelemetrySection, CollectorSection} from './settings-sections.js';
import {ProvidersSection} from './settings-providers.js';

const ORDER_BEFORE = ['General', 'Messages', 'Agents'];
const ORDER_AFTER = ['Environments', 'Providers', 'GitHub', 'Appearance', 'Peers', 'Security', 'About'];
const DEFAULT_KINDS = (choices) => choices.filter((kind) => !['update', 'done'].includes(kind));
const THEME_OPTIONS = THEMES.map((t) => ({value: t.id, label: themeText(t)}));
const MODE_LABELS = {light: 'Light', dark: 'Dark'};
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

const LEVEL_OPTIONS = LEVELS.map((l) => ({value: l, label: LEVEL_LABEL[l]}));

// attention.levels as one level picker per reason; each change saves the whole override list. The text
// is kept here too, so two quick picks both build on the first before it is saved.
function AttentionLevels({setting, onSave}) {
  const [text, setText] = useState(setting.value || '');
  useEffect(() => setText(setting.value || ''), [setting.value]);
  const moved = parseLevels(text);
  const pick = (reason) => (level) => {
    const next = withLevel(text, reason, level);
    setText(next);
    onSave(setting.key, next);
  };
  return html`<div data-key=${setting.key}><${Field} id="f-attention-levels" label=${html`${setting.key} <${Badge} tone=${setting.source === 'default' ? '' : 'accent'}>${setting.source}<//>`}
      hint="The level each reason raises. Needs you notifies, Check soon and On track don't, Idle hides the reason.">
    <div class="att-levels" role="group" aria-label="Level for each reason">${REASONS_BY_LEVEL.map(([reason, level, what]) => html`
      <div class="att-level" key=${reason}><label for=${'f-level-' + reason}><code>${reason}</code><span>${what}</span></label>
        <${Select} id=${'f-level-' + reason} value=${moved[reason] || level} options=${LEVEL_OPTIONS} disabled=${setting.read_only} onChange=${pick(reason)}/></div>`)}</div><//>
    ${!setting.read_only && setting.source === 'local.toml' && html`<${Button} size="sm" variant="ghost" onClick=${() => onSave(setting.key, null)}>Reset to default<//>`}</div>`;
}

// Settings → Attention: the stall time, the levels as pickers rather than text, and Clear done when I view it.
function AttentionSection({section, onSave}) {
  return html`<${Section} title="Attention" heading=${2}>${section.settings.map((s) => (s.key === 'attention.levels'
    ? html`<${AttentionLevels} key=${s.key} setting=${s} onSave=${onSave}/>`
    : html`<${SettingField} key=${s.key} setting=${s} onSave=${onSave}/>`))}<//>`;
}

// Re-renders when boot.js changes the root's theme or mode, as it does when the OS switches; returns a
// function that re-renders after a choice that leaves both attributes as they were.
function useRootTheme() {
  const [, setTick] = useState(0);
  useEffect(() => {
    const observer = new MutationObserver(() => setTick((t) => t + 1));
    observer.observe(document.documentElement, {attributes: true, attributeFilter: ['data-theme', 'data-mode']});
    return () => observer.disconnect();
  }, []);
  return () => setTick((t) => t + 1);
}

// ONSAVE, with each call sent after the one before has finished, so quick clicks reach the gateway
// default in the order they were made. onSave reports its own errors, so the chain never rejects.
function useInOrder(onSave) {
  const last = useRef(Promise.resolve());
  return (changes) => { last.current = last.current.then(() => onSave(changes)); };
}

// Theme, mode and density apply live. A choice stays in this browser and wins there; the registry keeps
// the latest one as the gateway default for browsers that have not chosen. The mode stays stored under
// a one-mode theme, so leaving that theme brings back the mode and Follow system the user had.
function AppearanceSection({settings, onSave}) {
  const byKey = Object.fromEntries(settings.map((s) => [s.key, s]));
  const refresh = useRootTheme();
  const save = useInOrder(onSave);
  const [dens, setDens] = useState(density);
  const look = appearance();
  const shown = resolved();
  const fixed = !canFollow(look.theme);
  const commit = (next) => {
    setAppearance(next);
    refresh();
    save({'appearance.theme': next.theme, 'appearance.mode': next.mode});
  };
  const pickDensity = (label) => {
    const value = Object.keys(DENSITY_LABELS).find((k) => DENSITY_LABELS[k] === label);
    setDensity(value);
    setDens(value);
    save({'appearance.density': value});
  };
  const themeRow = html`<${Field} id="appearance-theme" label="Theme" hint=${themeHint(look, shown)}>
    <${Select} id="appearance-theme" label="Theme" value=${look.theme} options=${THEME_OPTIONS} onChange=${(theme) => commit({...look, theme})}/><//>`;
  const modeRow = html`<${Field} id="appearance-mode" label="Mode" hint=${modeHint(look, shown)}>
    <${Seg} id="appearance-mode" label="Mode" options=${Object.values(MODE_LABELS)} value=${MODE_LABELS[shown.mode]} disabled=${fixed || look.mode === 'system'} onChange=${(label) => commit({...look, mode: label.toLowerCase()})}/><//>`;
  const followRow = html`<${Field} id="appearance-follow" label="Follow system" hint=${followHint(look)}>
    <${Switch} id="appearance-follow" label="Follow system" checked=${!fixed && look.mode === 'system'} disabled=${fixed} onChange=${(on) => commit({...look, mode: on ? 'system' : shown.mode})}/><//>`;
  const densityRow = html`<${Field} id="appearance-density" label="Density" hint=${byKey['appearance.density']?.description}>
    <${Seg} id="appearance-density" label="Density" options=${Object.values(DENSITY_LABELS)} value=${DENSITY_LABELS[dens]} onChange=${pickDensity}/><//>`;
  return html`<${Section} title="Appearance" heading=${2}>
    <p class="dx-note">The choice you make here applies in this browser. Browsers that have not chosen use the gateway default, which is the last choice saved here.</p>
    ${themeRow}${modeRow}${followRow}${densityRow}<//>`;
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
  // CHANGES is {key: value}; Appearance saves its theme and mode in one write.
  const saveAll = async (changes) => {
    try {
      const result = await api('/api/settings', 'PATCH', changes);
      setPending((p) => new Set([...p, ...(result.restart_required || [])]));
      setSections(result.sections);
      setError('');
    } catch (e) { setError(Object.keys(changes).join(', ') + ': ' + e.message); }
  };
  const save = (key, value) => saveAll({[key]: value});
  const named = (name) => (sections || []).find((s) => s.name === name);
  const known = [...ORDER_BEFORE, ...ORDER_AFTER];
  const middle = (sections || []).filter((s) => !known.includes(s.name)).map((s) => s.name);
  const registry = (name) => named(name) && (name === 'Attention'
    ? html`<${AttentionSection} key=${name} section=${named(name)} onSave=${save}/>`
    : html`<${RegistrySection} key=${name} section=${named(name)} onSave=${save}>${name === 'Updates' && html`<${UpdatesSection}/>`}${name === 'Telemetry' && html`<${TelemetrySection}/><${CollectorSection}/>`}<//>`);
  return html`<${TopBar} crumb="Settings"><a href="/">Sessions</a><//>
    <main class="dx-page"><p class="dx-note">Gateway-wide settings. Each value shows where it comes from; changes are saved to <code>local.toml</code> on this machine.</p>
    ${pending.size > 0 && html`<${RestartBar}/>`}
    ${error && html`<div role="alert"><${Empty} err title=${error}/></div>`}
    ${sections ? html`<${Stack}>
      ${[...ORDER_BEFORE, ...middle].map(registry)}
      <${Section} title="Environments" heading=${2}><${EnvironmentsSection}/><//>
      <${Section} title="Providers" heading=${2}><${ProvidersSection}/><//>
      <${Section} title="GitHub" heading=${2}><${GitHubSection}/><//>
      <${AppearanceSection} settings=${named('Appearance').settings} onSave=${saveAll}/>
      <${Placeholder} name="Peers" text="Pairing with other devbox gateways will be set up here once peer pairing ships."/>
      <${Section} title="Security" heading=${2}><${SecuritySection} about=${about}/><//>
      <${Section} title="About" heading=${2}><${AboutSection} about=${about}/><//><//>` : !error && html`<${Loading} rows=${5}/>`}</main>`;
}

render(html`<${App}/>`, document.getElementById('app'));
mountChrome();
