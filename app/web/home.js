// The home page: every session as a card (a row on a phone), grouped by what needs the user.
// Data comes from /api/sessions; devboxHome maps an entry to the session-card's props.
import {html, render, useState, useEffect, useRef, usePoll, registry, TopBar, Badge, Button, IconButton, Icon, Menu, Modal, Overlay, Field, Input, Select, Seg, Section, List, Row, Dot, Time, WorkItem, Empty, ErrorRetry, Loading} from 'devbox/ui';

const C = window.DEVBOX_CONFIG;
const H = window.devboxHome;
const S = window.devboxCards;
const viewUrl = (name) => `/view/${encodeURIComponent(name)}`;
const open = (url) => window.open(url, '_blank', 'noopener');
const api = (path, options) => fetch(path, options).then(async (r) => {
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || 'Request failed');
  return data;
});
const post = (path) => api(path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'});

const SORTS = [['last_activity_at', 'Last activity'], ['started_at', 'Start time'], ['name', 'Name'], ['agent', 'AI agent'], ['folder', 'Working folder'], ['repo', 'Repository']];
const GROUPS = [['state', 'Needs you first'], ['parent', 'Parent session'], ['none', 'None'], ['agent', 'AI agent'], ['folder', 'Working folder'], ['repo', 'Repository'], ['status', 'Status']];
const STATE_DOT = {waiting: 'waiting', working: 'accent', done: 'done'};

const asOptions = (pairs) => pairs.map(([value, label]) => ({value, label}));

function stored(key, allowed, fallback) {
  try { const v = localStorage.getItem('devbox.cards.' + key); return allowed.includes(v) ? v : fallback; } catch { return fallback; }
}
function remember(key, value) {
  try { localStorage.setItem('devbox.cards.' + key, value); } catch {}
}

// Matches the density breakpoint in boot.js: a phone gets rows instead of a card grid.
function usePhone() {
  const query = '(max-width: 700px)';
  const [phone, setPhone] = useState(matchMedia(query).matches);
  useEffect(() => {
    const m = matchMedia(query), on = () => setPhone(m.matches);
    m.addEventListener('change', on);
    return () => m.removeEventListener('change', on);
  }, []);
  return phone;
}

function menuItems(s) {
  return [s.connection !== 'connected' && {id: 'reconnect', icon: 'refresh', label: 'Reconnect'},
    {id: 'report', icon: 'flag', label: 'Report a problem'},
    s.kind !== 'shell' && {id: 'adopt', icon: 'handoff', label: S.parentOf(s) ? 'Move…' : 'Adopt…'},
    '-', {id: 'kill', icon: 'trash', label: 'Kill session…', danger: true}].filter(Boolean);
}

// What the card has no slot for: unread messages, an ended parent, children and a disconnect.
function CardNotes({s, sessions}) {
  const kids = S.summary(sessions, s.name);
  return html`${S.parentEnded(sessions, s) && html`<${Badge} title=${'Its parent session ' + S.parentOf(s) + ' has ended'}>parent ended<//>`}
    ${s.unread > 0 && html`<${Badge} icon="message" title="Unread devbox messages (devbox-msg inbox)">${s.unread}<//>`}
    ${kids.total > 0 && html`<${Badge} title=${'Direct children, with the state of every session below this one'}>${kids.children} ${kids.children === 1 ? 'child' : 'children'}<//>`}
    ${s.connection !== 'connected' && html`<${Badge} tone="bad">${s.connection}<//>`}`;
}

function CardActions({s, sessions, onMenu}) {
  return html`<${CardNotes} s=${s} sessions=${sessions}/>
    <a class="dx-btn sm ghost" href=${`/s/${s.port - C.portStart}/`} target="_blank" rel="noopener"><${Icon} n="terminal"/>Terminal</a>
    <a class="dx-btn sm" href=${viewUrl(s.name)} target="_blank" rel="noopener">Open</a>
    <${Menu} items=${menuItems(s)} onPick=${(id) => onMenu(id, s)}/>`;
}

function Cards({items, sessions, onMenu}) {
  const Card = registry.get('session-card');
  return html`<div class="home-grid">${items.map((s) => html`<div class="home-card" key=${s.name} onClick=${openUnlessControl(s.name)}><${Card} session=${H.cardSession(s, sessions)} actions=${html`<${CardActions} s=${s} sessions=${sessions} onMenu=${onMenu}/>`}/></div>`)}</div>`;
}

// A PR pill that links to the PR; a tap on it does not also open the session.
function PRLink({pr}) {
  const Badge = registry.get('pr-badge');
  return html`<a class="home-pr" href=${pr.url} target="_blank" rel="noopener noreferrer" onClick=${(e) => e.stopPropagation()}><${Badge} pr=${pr}/></a>`;
}

// A click on a link inside the row (work item, PR) follows the link and does not open the session.
const openUnlessLink = (name) => (e) => { if (!e.target.closest('a')) open(viewUrl(name)); };

// A click anywhere on a card opens the session, except on its own links, buttons and menu.
const openUnlessControl = (name) => (e) => {
  if (!e.target.closest('a, button, input, select, textarea, [role=menu], [role=menuitem], [role=dialog]')) open(viewUrl(name));
};

function SessionRow({s, sessions, onMenu}) {
  const c = H.cardSession(s, sessions);
  return html`<${Row} onClick=${openUnlessLink(s.name)} lead=${html`<${Dot} tone=${STATE_DOT[c.state]} pulse=${c.state === 'waiting'}/><span class="dx-sr">${c.state}</span>`} title=${html`<b>${c.title || c.name}</b>`}
    meta=${html`<span class="mono">${c.name}</span>${c.wi && html`<${WorkItem} wi=${c.wi}/>`}${c.needs && html`<${Badge} tone="waiting" icon="flag">${c.needs}<//>`}${c.todo && html`<span class="mono">${c.todo[0]}/${c.todo[1]}</span>`}${c.blocked && html`<${Badge} tone="bad" icon="alert">${c.blocked === true ? 1 : c.blocked} blocked<//>`}<${CardNotes} s=${s} sessions=${sessions}/>${c.prs.map((pr) => (pr.url ? html`<${PRLink} key=${pr.repo + pr.n} pr=${pr}/>` : html`<${registry.get('pr-badge')} key=${pr.repo + pr.n} pr=${pr}/>`))}`}
    trail=${html`<${Time} t=${c.age}/><${Menu} items=${menuItems(s)} onPick=${(id) => onMenu(id, s)}/>`}/>`;
}

function Rows({items, sessions, onMenu}) {
  return html`<${List}>${items.map((s) => html`<${SessionRow} key=${s.name} s=${s} sessions=${sessions} onMenu=${onMenu}/>`)}<//>`;
}

function groupTitle(group, how, count, items) {
  if (how === 'parent') return (group ? 'Children of ' + group : 'Sessions') + ' · ' + count + (group && S.aggregate(items) ? ' — ' + S.aggregate(items) : '');
  return (group || 'Sessions') + ' · ' + count;
}

function Groups({groups, how, sessions, phone, onMenu}) {
  const Body = phone ? Rows : Cards;
  return groups.map(([group, items]) => {
    const title = groupTitle(group, how, items.length, items);
    return phone
      ? html`<${Section} key=${group} title=${title} heading=${2}><${Body} items=${items} sessions=${sessions} onMenu=${onMenu}/><//>`
      : html`<section key=${group}><h2 class="home-ghead">${title}</h2><${Body} items=${items} sessions=${sessions} onMenu=${onMenu}/></section>`;
  });
}

function arrange(sessions, view) {
  const shown = sessions.filter((s) => H.matches(s, view.filter));
  if (view.group === 'state') return H.buckets(S.arrange(shown, view.sort, view.direction, 'none').flatMap(([, items]) => items));
  const groups = S.arrange(shown, view.sort, view.direction, view.group);
  return view.group === 'parent' && groups.length < 2 ? groups.map(([, items]) => ['', items]) : groups;
}

function ViewControls({view, set}) {
  const change = (key) => (value) => {
    const next = {...view, [key]: value};
    if (key === 'sort') next.direction = ['started_at', 'last_activity_at'].includes(value) ? 'desc' : 'asc';
    for (const k of ['sort', 'direction', 'group']) remember(k, next[k]);
    set(next);
  };
  return html`<div class="home-controls">
    <${Field} id="sort" label="Sort by"><${Select} id="sort" value=${view.sort} options=${asOptions(SORTS)} onChange=${change('sort')}/><//>
    <${Field} id="direction" label="Order"><${Select} id="direction" value=${view.direction} options=${asOptions([['desc', 'Descending'], ['asc', 'Ascending']])} onChange=${change('direction')}/><//>
    <${Field} id="group" label="Group by"><${Select} id="group" value=${view.group} options=${asOptions(GROUPS)} onChange=${change('group')}/><//></div>`;
}

function KillModal({s, sessions, onClose, onKill, error}) {
  const shells = sessions.filter((o) => o.kind === 'shell' && S.parentOf(o) === s.name).map((o) => o.name);
  return html`<${Overlay} onClose=${onClose}><${Modal} title=${'Kill ' + (s.title || s.name) + '?'} sub=${'Ends ' + s.name + ' for good.'} onClose=${onClose}
    footer=${html`<${Button} variant="ghost" onClick=${onClose}>Keep it<//><${Button} variant="danger" icon="trash" onClick=${onKill}>Kill session<//>`}>
    ${shells.length > 0 && html`<p>Its scratch shells end with it: ${shells.join(', ')}.</p>`}
    ${error && html`<${Empty} err title=${error}/>`}<//><//>`;
}

function NewSessionModal({onClose, onCreated}) {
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
      open(viewUrl(s.name));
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

// The OpenBao sign-in. The token stays on the server: the browser only sees the sign-in URL and a status.
function baoText(s) {
  if (s.error) return s.error;
  if (!s.logged_in) return 'Not logged in';
  return 'Logged in' + (s.display_name ? ' as ' + s.display_name : '') + (s.expires_in ? ', expires in ' + Math.max(1, Math.round(s.expires_in / 60)) + ' min' : '');
}

function BaoLogin() {
  const [status, setStatus] = useState('');
  const [busy, setBusy] = useState(false);
  const check = () => api('/api/bao').then((s) => setStatus(baoText(s))).catch(() => setStatus(C.baoLabel + ' status unavailable'));
  usePoll(check, 60000);
  const login = async () => {
    // Open the tab inside the click so popup blockers allow it, then point it at the sign-in URL.
    const tab = window.open('', '_blank');
    setBusy(true); setStatus('Starting login…');
    try {
      const d = await post('/api/bao/login');
      if (tab) { tab.opener = null; tab.location = d.auth_url; } else location.href = d.auth_url;
      setStatus('Finish signing in in the new tab (valid for 5 min).');
    } catch (e) { if (tab) tab.close(); setStatus(e.message); } finally { setBusy(false); }
  };
  return html`<div class="home-bao"><${Button} loading=${busy} onClick=${login}>Log in to ${C.baoLabel}<//><span class="home-status" aria-live="polite">${status}</span></div>`;
}

function useSessions() {
  const [state, setState] = useState({sessions: null, error: ''});
  // Every entry point (poll, kill, reconnect, retry) shares one counter, so an older answer never lands after a newer one.
  const latest = useRef(0);
  const refresh = () => {
    const mine = ++latest.current;
    return api('/api/sessions').then((data) => {
      if (!Array.isArray(data)) throw new Error('Unable to load sessions');
      if (mine === latest.current) setState({sessions: data, error: ''});
    }).catch((e) => { if (mine === latest.current) setState((s) => ({...s, error: 'Could not refresh sessions: ' + e.message})); });
  };
  usePoll(refresh, 5000);
  return [state, refresh];
}

function Body({state, groups, view, phone, onMenu, refresh}) {
  if (state.sessions === null) return state.error ? html`<${ErrorRetry} text=${state.error} onRetry=${refresh}/>` : html`<${Loading}/>`;
  return html`${state.error && html`<${ErrorRetry} text=${state.error} onRetry=${refresh}/>`}
    ${groups.length ? html`<${Groups} groups=${groups} how=${view.group} sessions=${state.sessions} phone=${phone} onMenu=${onMenu}/>` : html`<${Empty} big title=${view.filter ? 'No session matches.' : 'No registered sessions'} hint=${view.filter ? 'Try a title, issue or repository.' : 'New session starts one.'}/>`}`;
}

function Home() {
  const [state, refresh] = useSessions();
  const phone = usePhone();
  const [view, setView] = useState({filter: '', sort: stored('sort', SORTS.map((o) => o[0]), 'last_activity_at'), direction: stored('direction', ['asc', 'desc'], 'desc'), group: stored('group', GROUPS.map((o) => o[0]), 'state')});
  const [killing, setKilling] = useState(null);
  const [killError, setKillError] = useState('');
  const [creating, setCreating] = useState(false);
  const sessions = state.sessions || [];
  const needing = sessions.filter((s) => s.status === 'waiting' || s.needs_open > 0).length;
  const [problem, setProblem] = useState('');
  const onMenu = async (id, s) => {
    setProblem('');
    if (id === 'kill') { setKillError(''); setKilling(s); return; }
    try {
      if (id === 'reconnect') { await post('/api/sessions/' + encodeURIComponent(s.name) + '/reconnect'); await refresh(); }
      if (id === 'report') window.devboxReport.open({session: s.name});
      if (id === 'adopt') await window.devboxMembership.joinPm(s.name, refresh);
    } catch (e) { setProblem(e.message); }
  };
  const kill = async () => {
    try { await api('/api/sessions/' + encodeURIComponent(killing.name), {method: 'DELETE'}); setKilling(null); await refresh(); } catch (e) { setKillError(e.message); }
  };
  return html`<${TopBar} crumb=${html`<b>Sessions</b>${needing > 0 && html`<${Badge} tone="waiting" icon="flag">${needing} need you<//>`}`}>
    <span class="tgrp"><${Seg} size="sm" label="View" options=${['List', 'Graph']} value="List" onChange=${(v) => { if (v === 'Graph') location.href = '/graph'; }}/>
    <${Input} id="home-filter" label="Filter sessions" placeholder="Filter by title, issue or repo" value=${view.filter} onInput=${(filter) => setView({...view, filter})}/>
    <${Button} variant="primary" icon="plus" onClick=${() => setCreating(true)}>New session<//>
    <${IconButton} icon="sliders" label="Settings" onClick=${() => { location.href = '/settings'; }}/>
    <${IconButton} icon="flag" label="Report a problem" onClick=${() => window.devboxReport.open()}/></span><//>
    <main class="home">
      ${C.bao && html`<${BaoLogin}/>`}
      <${ViewControls} view=${view} set=${setView}/>
      ${problem && html`<${Empty} err title=${problem}/>`}
      <p class="home-count" aria-live="polite">${state.sessions ? (sessions.length ? sessions.length + ' sessions' : '') : 'Loading sessions…'}</p>
      <${Body} state=${state} groups=${arrange(sessions, view)} view=${view} phone=${phone} onMenu=${onMenu} refresh=${refresh}/>
    </main>
    ${killing && html`<${KillModal} s=${killing} sessions=${sessions} error=${killError} onClose=${() => setKilling(null)} onKill=${kill}/>`}
    ${creating && html`<${NewSessionModal} onClose=${() => setCreating(false)} onCreated=${() => { setCreating(false); refresh(); }}/>`}`;
}

render(html`<${Home}/>`, document.getElementById('home'));
