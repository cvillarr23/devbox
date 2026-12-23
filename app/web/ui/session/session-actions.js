// The session actions menu: Open, Terminal, Hand off, Hand off to a new session, Restart and Kill, the
// same ⋯ on a card, a rail row, the child view and the session's own top bar. Kill always asks first, and
// the dialog lists what the kill hands up (open Needs-me items) and what it leaves behind (open PRs).
// Hand off to a new session asks too, listing the children that move to the successor.
import {h, render} from 'preact';
import {useState, useEffect, useRef} from 'preact/hooks';
import {html} from '../base/html.js';
import {Menu} from '../containers/menu.js';
import {Modal, Overlay} from '../containers/overlay.js';
import {Button} from '../base/button.js';
import {Empty, Loading} from '../base/states.js';
import {PR} from '../base/badge.js';

const HANDOFF_PROMPT = 'Write a hand-off (devbox-handoff skill).';
const SUCCEED_PROMPT = 'Hand off to a new session: update your hand-off with devbox handoff write, then run devbox succeed. '
  + 'Your children move to the successor and this session ends once it has started.';
const enc = encodeURIComponent;

// A PM past the high context level pays for every further turn, so the succession entry says so. A worker's agent auto-compacts.
const succeedItem = (s) => ({id: 'succeed', icon: 'handoff', label: 'Hand off to a new session…',
  ...(s.usage && s.usage.level === 'high' && (s.children || []).length ? {suggested: true, hint: 'Context is large'} : {})});

// The menu's entries for session S. HIDE names ids that don't apply here (the page you are on
// has no Open); EXTRA are page-specific entries kept above the divider.
export function actionItems(s, {hide = [], extra = []} = {}) {
  const items = [
    {id: 'open', icon: 'ext', label: 'Open'},
    {id: 'terminal', icon: 'terminal', label: 'Terminal'},
    s.kind !== 'shell' && s.handoff !== 'off' && {id: 'handoff', icon: 'handoff', label: 'Hand off'},
    s.kind !== 'shell' && succeedItem(s),
    {id: 'restart', icon: 'refresh', label: 'Restart'}]
    .filter((it) => it && !hide.includes(it.id));
  return [...items, ...extra.map(({id, icon, label}) => ({id, icon, label})), '-', {id: 'kill', icon: 'trash', label: 'Kill session…', danger: true}];
}

// Where the open Needs-me items go when SESSION ends: its nearest live ancestor, or '' when it has none.
export function handUpTarget(session, sessions) {
  const byName = new Map(sessions.map((o) => [o.name, o]));
  const parent = session.parent_gone ? undefined : byName.get(parentName(session));
  return parent ? parent.name : '';
}

const parentName = (s) => String(s.parent || '').split(':')[0];

// The sessions that move to SESSION's successor: its live children, scratch shells excluded.
export const childrenOf = (session, sessions) => sessions.filter((o) => o.kind !== 'shell' && !o.parent_gone && parentName(o) === session.name).map((o) => o.name);

// The scratch shells that end with their parent.
export const shellsOf = (session, sessions) => sessions.filter((o) => o.kind === 'shell' && parentName(o) === session.name).map((o) => o.name);

// Names with a restart in flight, shared by every menu for that session: overlapping forced reconnects would kill each other's terminal.
const restarting = new Set();

const open = (url) => window.open(url, '_blank', 'noopener');

async function call(path, options) {
  const r = await fetch(path, options);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || 'Request failed (' + r.status + ')');
  return data;
}

const post = (name, action, body) => call('/api/sessions/' + enc(name) + action, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body || {})});

const LIFECYCLE = {draft: 'draft', merged: 'merged', closed: 'closed'};
const CHECKS = {SUCCESS: 'pass', FAILURE: 'fail', ERROR: 'fail', PENDING: 'pending', EXPECTED: 'pending'};

// A watcher PR ({ref: 'acme/web#12', lifecycle, checks, url}) as the PR component's props; null when merged, closed or unparseable.
export function openPr(pr) {
  const m = /^(.*)#(\d+)$/.exec(String((pr && pr.ref) || ''));
  if (!m || pr.lifecycle === 'merged' || pr.lifecycle === 'closed') return null;
  return {repo: m[1], n: Number(m[2]), state: LIFECYCLE[pr.lifecycle] || 'open', title: pr.title, url: pr.url, checks: CHECKS[pr.checks]};
}

// What a kill affects, read live when the dialog opens. A part that could not load says so.
export function useKillImpact(session) {
  const [impact, setImpact] = useState({loading: true, needs: [], prs: [], error: ''});
  const latest = useRef(0);
  const load = () => {
    const mine = ++latest.current;
    setImpact((i) => ({...i, loading: true, error: ''}));
    Promise.all([call('/api/sessions/' + enc(session.name) + '/widgets/needs'), call('/api/sessions')])
      .then(([doc, all]) => {
        if (mine !== latest.current) return;
        const live = all.find((o) => o.name === session.name) || session;
        setImpact({loading: false, error: '', needs: (doc.items || []).filter((i) => i.state === 'open'), prs: (live.pr_list || []).map(openPr).filter(Boolean), sessions: all});
      })
      .catch((e) => { if (mine === latest.current) setImpact((i) => ({...i, loading: false, error: e.message})); });
  };
  useEffect(() => { load(); return () => { latest.current++; }; }, [session.name]);
  return [impact, load];
}

function ImpactList({title, children}) {
  return html`<div><h5 class="dx-impact-h">${title}</h5>${children}</div>`;
}

export function KillBody({session, impact, sessions, onRetry}) {
  const all = impact.sessions || sessions || [];
  const target = handUpTarget(all.find((o) => o.name === session.name) || session, all);
  const shells = shellsOf(session, all);
  if (impact.loading) return html`<${Loading}/>`;
  return html`${impact.error && html`<${Empty} err title=${'Could not load what this affects: ' + impact.error}/>`}
    ${impact.error && html`<${Button} size="sm" variant="ghost" onClick=${onRetry}>Retry<//>`}
    ${!impact.error && html`<${ImpactList} title=${impact.needs.length ? impact.needs.length + ' open Needs-me item' + (impact.needs.length === 1 ? '' : 's') + (target ? ' hand up to ' + target : ' are archived: no live parent') : 'No open Needs-me items'}>
      ${impact.needs.length > 0 && html`<ul class="dx-impact">${impact.needs.map((n) => html`<li key=${n.id}>${n.text || n.title || n.id}</li>`)}</ul>`}<//>
    <${ImpactList} title=${impact.prs.length ? impact.prs.length + ' open PR' + (impact.prs.length === 1 ? '' : 's') + ' stay open' : 'No open PRs'}>
      ${impact.prs.length > 0 && html`<ul class="dx-impact">${impact.prs.map((p) => html`<li key=${(p.repo || '') + p.n}><${PR} pr=${p}/></li>`)}</ul>`}<//>`}
    ${shells.length > 0 && html`<p>Its scratch shells end with it: ${shells.join(', ')}.</p>`}`;
}

export function KillDialog({session, sessions, onClose, onKilled}) {
  const [impact, reload] = useKillImpact(session);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const kill = async () => {
    setBusy(true); setError('');
    try { await call('/api/sessions/' + enc(session.name), {method: 'DELETE'}); onKilled(); }
    catch (e) { setError(e.message); setBusy(false); }
  };
  return html`<div onClick=${(e) => e.stopPropagation()}><${Overlay} onClose=${busy ? undefined : onClose}><${Modal} scroll title=${'Kill ' + (session.title || session.name) + '?'} sub=${'Ends ' + session.name + ' for good.'} onClose=${busy ? undefined : onClose}
    footer=${html`<${Button} variant="ghost" disabled=${busy} onClick=${onClose}>Keep it<//><${Button} variant="danger" icon="trash" loading=${busy} disabled=${impact.loading || !!impact.error} onClick=${kill}>Kill session<//>`}>
    <${KillBody} session=${session} impact=${impact} sessions=${sessions} onRetry=${reload}/>
    ${error && html`<${Empty} err title=${error}/>`}<//><//></div>`;
}

export function SucceedBody({session, impact, sessions, onRetry}) {
  if (impact.loading) return html`<${Loading}/>`;
  if (impact.error) return html`<${Empty} err title=${'Could not load what this affects: ' + impact.error}/><${Button} size="sm" variant="ghost" onClick=${onRetry}>Retry<//>`;
  const kids = childrenOf(session, impact.sessions || sessions || []);
  const shells = shellsOf(session, impact.sessions || sessions || []);
  return html`<p>${session.name} writes a hand-off and starts a successor beside it, then ends once the successor has started.</p>
    <${ImpactList} title=${kids.length ? kids.length + ' child' + (kids.length === 1 ? '' : 'ren') + ' move to the successor' : 'No children to move'}>
      ${kids.length > 0 && html`<ul class="dx-impact">${kids.map((k) => html`<li key=${k}>${k}</li>`)}</ul>`}<//>
    <${ImpactList} title=${impact.needs.length ? impact.needs.length + ' open Needs-me item' + (impact.needs.length === 1 ? '' : 's') + ' move to the successor' : 'No open Needs-me items'}><//>
    ${shells.length > 0 && html`<p>Its scratch shells end with it: ${shells.join(', ')}.</p>`}`;
}

// Asks before typing the succession prompt into SESSION's agent, which writes the hand-off and runs devbox succeed.
export function SucceedDialog({session, sessions, onClose, onSent, beforeInput}) {
  const [impact, reload] = useKillImpact(session);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const send = async () => {
    setBusy(true); setError('');
    try { if (beforeInput) await beforeInput(session); await post(session.name, '/input', {text: SUCCEED_PROMPT}); onSent(); }
    catch (e) { setError(e.message); setBusy(false); }
  };
  return html`<div onClick=${(e) => e.stopPropagation()}><${Overlay} onClose=${busy ? undefined : onClose}><${Modal} scroll title=${'Hand ' + (session.title || session.name) + ' off to a new session?'} sub=${'Asks the agent in ' + session.name + ' to hand over and end.'} onClose=${busy ? undefined : onClose}
    footer=${html`<${Button} variant="ghost" disabled=${busy} onClick=${onClose}>Not now<//><${Button} variant="primary" icon="handoff" loading=${busy} disabled=${impact.loading || !!impact.error} onClick=${send}>Hand off<//>`}>
    <${SucceedBody} session=${session} impact=${impact} sessions=${sessions} onRetry=${reload}/>
    ${error && html`<${Empty} err title=${error}/>`}<//><//></div>`;
}

// The ⋯ menu for SESSION plus the dialog it can open.
// urls: {open, terminal}; extra: [{id, icon, label, run}]; hide: ids left out; sessions: the list, for the hand-up target.
// onKill(session), when given, takes over the Kill dialog so a page can host it outside a list that regroups.
// beforeInput(session) runs before Hand off types into the session (a page's typing-lease release).
// onChanged() runs after Restart; onKilled() after Kill; onError(message) reports a failed action.
export function SessionActions({session, sessions = [], urls = {}, extra = [], hide = [], onChanged, onKilled, onKill, onError, beforeInput}) {
  const [killing, setKilling] = useState(false);
  const [succeeding, setSucceeding] = useState(false);
  const fail = (e) => { if (onError) onError(e.message || String(e)); };
  const pick = async (id) => {
    const own = extra.find((x) => x.id === id);
    if (own) return own.run(session);
    try {
      if (id === 'open') open(urls.open || '/view/' + enc(session.name));
      if (id === 'terminal') open(urls.terminal);
      if (id === 'handoff') { if (beforeInput) await beforeInput(session); await post(session.name, '/input', {text: HANDOFF_PROMPT}); }
      if (id === 'succeed') setSucceeding(true);
      if (id === 'restart' && !restarting.has(session.name)) {
        restarting.add(session.name);
        try { await post(session.name, '/reconnect', {force: true}); if (onChanged) onChanged(); } finally { restarting.delete(session.name); }
      }
      if (id === 'kill') { if (onKill) onKill(session); else setKilling(true); }
    } catch (e) { fail(e); }
  };
  return html`<${Menu} label="Session actions" sheetTitle=${session.title || session.name} items=${actionItems(session, {hide, extra})} onPick=${pick}/>
    ${succeeding && html`<${SucceedDialog} session=${session} sessions=${sessions} beforeInput=${beforeInput} onClose=${() => setSucceeding(false)} onSent=${() => setSucceeding(false)}/>`}
    ${killing && html`<${KillDialog} session=${session} sessions=${sessions} onClose=${() => setKilling(false)} onKilled=${() => { setKilling(false); if (onKilled) onKilled(); }}/>`}`;
}

// For code that draws plain elements (the workspace modules, view.html): draw the menu into one.
export function mount(el, props) {
  render(h(SessionActions, props), el);
}
export function unmount(el) {
  render(null, el);
}
