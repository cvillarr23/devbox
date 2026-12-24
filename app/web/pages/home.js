// The home page: every session as a card (a row on a phone), grouped by what needs the user.
// Data comes from /api/sessions; home-model.js maps an entry to the session-card's props.
import {html, render, useState, useEffect, useRef, usePoll, registry, TopBar, PageActions, NewSessionModal, Badge, ContextBadge, StuckBadge, Button, Icon, Menu, Modal, Overlay, SessionActions, KillDialog, Field, Input, Select, Seg, Section, List, Row, Dot, Time, WorkItem, Empty, ErrorRetry, Loading} from 'devbox/ui';
import * as H from '../ui/session/home-model.js';
import * as S from '../ui/session/cards-model.js';
import {autoEntries, metaBody} from '../ui/session/auto-settings.js';
import {joinPm} from '../ui/session/membership.js';
import {openReport} from '../ui/app/report-dialog.js';
import {mountUpdateBanner} from '../ui/app/update-banner.js';

const C = window.DEVBOX_CONFIG;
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

// The ⋯ menu every card and row carries; Report and Adopt are the home page's own entries.
function SessionMenu({s, sessions, refresh, report, kill}) {
  const extra = [
    s.kind !== 'shell' && {id: 'adopt', icon: 'handoff', label: S.parentOf(s) ? 'Move…' : 'Adopt…', run: () => joinPm(s.name, refresh).catch((e) => report(e.message))},
    ...(s.kind !== 'shell' ? autoEntries(s, (patch) => api('/api/sessions/' + encodeURIComponent(s.name) + '/meta',
      {method: 'PATCH', headers: {'Content-Type': 'application/json'}, body: metaBody(patch)}).then(refresh).catch((e) => report(e.message))) : []),
    {id: 'report', icon: 'flag', label: 'Report a problem', run: () => openReport({session: s.name})}].filter(Boolean);
  return html`<${SessionActions} session=${s} sessions=${sessions} extra=${extra} urls=${{terminal: `/s/${s.port - C.portStart}/`}} onChanged=${refresh} onKill=${kill} onError=${report}/>`;
}

// What the card has no slot for: unread messages, an ended parent, children and a disconnect.
function CardNotes({s, sessions}) {
  const kids = S.summary(sessions, s.name);
  return html`${S.parentEnded(sessions, s) && html`<${Badge} title=${'Its parent session ' + S.parentOf(s) + ' has ended'}>parent ended<//>`}
    ${s.unread > 0 && html`<${Badge} icon="message" title="Unread devbox messages (devbox-msg inbox)">${s.unread}<//>`}
    ${kids.total > 0 && html`<${Badge} title=${'Direct children, with the state of every session below this one'}>${kids.children} ${kids.children === 1 ? 'child' : 'children'}<//>`}
    ${s.connection !== 'connected' && html`<${Badge} tone="bad">${s.connection}<//>`}`;
}

function CardActions({s, sessions, menu}) {
  return html`<${CardNotes} s=${s} sessions=${sessions}/>
    <${SessionMenu} s=${s} sessions=${sessions} ...${menu}/>`;
}

function Cards({items, sessions, menu}) {
  const Card = registry.get('session-card');
  return html`<div class="home-grid">${items.map((s) => html`<div class="home-card" key=${s.name} onClick=${openUnlessControl(s.name)}><${Card} session=${H.cardSession(s, sessions)} actions=${html`<${CardActions} s=${s} sessions=${sessions} menu=${menu}/>`}/></div>`)}</div>`;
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

function SessionRow({s, sessions, menu}) {
  const c = H.cardSession(s, sessions);
  return html`<${Row} onClick=${openUnlessLink(s.name)} lead=${html`<${Dot} tone=${STATE_DOT[c.state]} pulse=${c.state === 'waiting'}/><span class="dx-sr">${c.state}</span>`} title=${html`<b>${c.title || c.name}</b>`}
    meta=${html`<span class="mono">${c.name}</span>${c.wi && html`<${WorkItem} wi=${c.wi}/>`}${c.needs && html`<${Badge} tone="waiting" icon="flag">${c.needs}<//>`}<${StuckBadge} stuck=${c.stuck}/><${ContextBadge} context=${c.context}/>${c.todo && html`<span class="mono">${c.todo[0]}/${c.todo[1]}</span>`}${c.blocked && html`<${Badge} tone="bad" icon="alert">${c.blocked === true ? 1 : c.blocked} blocked<//>`}<${CardNotes} s=${s} sessions=${sessions}/>${c.prs.map((pr) => (pr.url ? html`<${PRLink} key=${pr.repo + pr.n} pr=${pr}/>` : html`<${registry.get('pr-badge')} key=${pr.repo + pr.n} pr=${pr}/>`))}`}
    trail=${html`<${Time} t=${c.age}/><${SessionMenu} s=${s} sessions=${sessions} ...${menu}/>`}/>`;
}

function Rows({items, sessions, menu}) {
  return html`<${List}>${items.map((s) => html`<${SessionRow} key=${s.name} s=${s} sessions=${sessions} menu=${menu}/>`)}<//>`;
}

function groupTitle(group, how, count, items) {
  if (how === 'parent') return (group ? 'Children of ' + group : 'Sessions') + ' · ' + count + (group && S.aggregate(items) ? ' — ' + S.aggregate(items) : '');
  return (group || 'Sessions') + ' · ' + count;
}

function Groups({groups, how, sessions, phone, menu}) {
  const Body = phone ? Rows : Cards;
  return groups.map(([group, items]) => {
    const title = groupTitle(group, how, items.length, items);
    return phone
      ? html`<${Section} key=${group} title=${title} heading=${2}><${Body} items=${items} sessions=${sessions} menu=${menu}/><//>`
      : html`<section key=${group}><h2 class="home-ghead">${title}</h2><${Body} items=${items} sessions=${sessions} menu=${menu}/></section>`;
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

function Body({state, groups, view, phone, menu, refresh}) {
  if (state.sessions === null) return state.error ? html`<${ErrorRetry} text=${state.error} onRetry=${refresh}/>` : html`<${Loading}/>`;
  return html`${state.error && html`<${ErrorRetry} text=${state.error} onRetry=${refresh}/>`}
    ${groups.length ? html`<${Groups} groups=${groups} how=${view.group} sessions=${state.sessions} phone=${phone} menu=${menu}/>` : html`<${Empty} big title=${view.filter ? 'No session matches.' : 'No registered sessions'} hint=${view.filter ? 'Try a title, issue or repository.' : 'New session starts one.'}/>`}`;
}

function Home() {
  const [state, refresh] = useSessions();
  const phone = usePhone();
  const [view, setView] = useState({filter: '', sort: stored('sort', SORTS.map((o) => o[0]), 'last_activity_at'), direction: stored('direction', ['asc', 'desc'], 'desc'), group: stored('group', GROUPS.map((o) => o[0]), 'state')});
  const [creating, setCreating] = useState(false);
  const sessions = state.sessions || [];
  const needing = sessions.filter((s) => s.status === 'waiting' || s.needs_open > 0).length;
  const [problem, setProblem] = useState('');
  const [killing, setKilling] = useState(null);
  const menu = {refresh, report: setProblem, kill: setKilling};
  return html`<${TopBar} crumb=${html`<b>Sessions</b>${needing > 0 && html`<${Badge} tone="waiting" icon="flag">${needing} need you<//>`}`}>
    <span class="tgrp"><${Seg} size="sm" label="View" options=${['List', 'Graph']} value="List" onChange=${(v) => { if (v === 'Graph') location.href = '/graph'; }}/>
    <${Input} id="home-filter" label="Filter sessions" placeholder="Filter by title, issue or repo" value=${view.filter} onInput=${(filter) => setView({...view, filter})}/>
    <${PageActions} onNew=${() => setCreating(true)}/></span><//>
    <main class="home">
      ${C.bao && html`<${BaoLogin}/>`}
      <${ViewControls} view=${view} set=${setView}/>
      ${problem && html`<${Empty} err title=${problem}/>`}
      <p class="home-count" aria-live="polite">${state.sessions ? (sessions.length ? sessions.length + ' sessions' : '') : 'Loading sessions…'}</p>
      <${Body} state=${state} groups=${arrange(sessions, view)} view=${view} phone=${phone} menu=${menu} refresh=${refresh}/>
    </main>
    ${killing && html`<${KillDialog} session=${killing} sessions=${sessions} onClose=${() => setKilling(null)} onKilled=${() => { setKilling(null); refresh(); }}/>`}
    ${creating && html`<${NewSessionModal} onClose=${() => setCreating(false)} onCreated=${() => { setCreating(false); refresh(); }}/>`}`;
}

render(html`<${Home}/>`, document.getElementById('home'));
mountUpdateBanner(document.getElementById('update'));
