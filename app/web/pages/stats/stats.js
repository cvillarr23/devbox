// The stats page: this install's sessions, estimated cost and reliability over 7, 30 or 90 UTC days,
// from GET /api/stats (the numbers `devbox stats` prints). ?range= keeps the view in the URL.
import {html, render, useState, useEffect, useRef, TopBar, PageActions, NewSessionModal, Seg, Icon, Stat, StatGroup, BarList, DayBars,
  Empty, ErrorRetry, Loading, registry} from 'devbox/ui';
import * as M from '../../ui/session/stats-model.js';

const QUERY = new URLSearchParams(location.search);

/** One /api/stats read per range, the newest winning: a ticket drops an answer that a later range superseded. */
function useStats(range) {
  const [state, setState] = useState({data: null, error: '', loading: true});
  const ticket = useRef(0);
  const load = () => {
    const mine = ++ticket.current;
    setState((s) => ({...s, loading: true}));
    fetch('/api/stats?' + new URLSearchParams({since: M.sinceOf(range)})).then(async (r) => {
      const data = await r.json().catch(() => null);
      if (!r.ok || !data || !data.summary) throw new Error((data && data.error) || 'HTTP ' + r.status);
      if (mine === ticket.current) setState({data, error: '', loading: false});
    }).catch((e) => { if (mine === ticket.current) setState((s) => ({...s, error: 'Could not load stats: ' + e.message, loading: false})); });
  };
  useEffect(load, [range]);
  return [state, load];
}

function keepInUrl(range) {
  const url = new URL(location.href);
  url.searchParams.set('range', range);
  history.replaceState(null, '', url);
}

const tiles = (items) => items.map((t) => html`<${Stat} key=${t.label} label=${t.label} value=${t.value} hint=${t.hint}/>`);

function Sessions({s, Shell}) {
  return html`<${Shell} title="Sessions" heading=${2}><div class="stats-body">
    <div class="stats-pair"><${DayBars} label="Sessions ended per day" days=${M.days(s.per_day, 'sessions')}/>
      <${DayBars} label="PRs merged per day" days=${M.days(s.per_day, 'prs_merged')}/></div>
    <div class="stats-pair"><${BarList} label="Sessions by agent" rows=${M.breakdown(s.sessions.by_agent)}/>
      <${BarList} label="Sessions by environment" rows=${M.breakdown(s.sessions.by_env_type)}/></div></div><//>`;
}

function Cost({s, Shell}) {
  return html`<${Shell} title="Estimated cost" heading=${2}><div class="stats-body">
    <${DayBars} label="Cost per day" days=${M.days(s.per_day, 'cost_usd', M.usd)}/>
    <${BarList} label="Cost by model family" rows=${M.families(s.cost)} empty="No spend in this range."/>
    <${BarList} label="Cost by role" rows=${M.breakdown(s.cost.by_role, M.usd)} empty="No spend in this range."/></div><//>`;
}

function Reliability({s, Shell}) {
  const rel = s.reliability;
  return html`<${Shell} title="Reliability" heading=${2}><div class="stats-body">
    <${BarList} label="Per 100 ended sessions (count)" rows=${M.reliability(rel)}/>
    <${StatGroup} label="Status tick">${tiles(M.tick(rel))}<//></div><//>`;
}

function Report({state, retry, range}) {
  if (state.error && !state.data) return html`<${ErrorRetry} text=${state.error} onRetry=${retry}/>`;
  if (!state.data) return html`<${Loading} rows=${4}/>`;
  const s = state.data.summary;
  const Shell = registry.get('widget-shell');
  const sum = html`<div class="stats-sum" aria-live="polite">Last ${M.sinceOf(range)} days (UTC). Costs are estimates at list prices; nothing leaves this machine.</div>`;
  if (M.isEmpty(s)) return html`${sum}<${Empty} big title="No session ended and nothing was spent in this range." hint="Try a longer range."/>`;
  return html`${state.error && html`<${ErrorRetry} text=${state.error} onRetry=${retry}/>`}${sum}
    <${StatGroup} label="Totals">${tiles(M.headline(s))}<//>
    <${Sessions} s=${s} Shell=${Shell}/><${Cost} s=${s} Shell=${Shell}/><${Reliability} s=${s} Shell=${Shell}/>`;
}

function Stats() {
  const [range, setRange] = useState(M.RANGES.includes(QUERY.get('range')) ? QUERY.get('range') : M.RANGES[0]);
  const [creating, setCreating] = useState(false);
  const [state, retry] = useStats(range);
  useEffect(() => keepInUrl(range), [range]);
  return html`<${TopBar} crumb=${html`<a class="stats-crumb" href="/">Sessions</a><${Icon} n="right"/><b>Stats</b>`}>
    <span class="tgrp"><a class="dx-btn sm ghost" href="/history"><${Icon} n="clock"/>History</a><${PageActions} onNew=${() => setCreating(true)}/></span><//>
    <main class="stats-main">
      <div class="stats-tools"><${Seg} size="sm" label="Range" options=${M.RANGES} value=${range} onChange=${setRange}/></div>
      <${Report} state=${state} retry=${retry} range=${range}/></main>
    ${creating && html`<${NewSessionModal} onClose=${() => setCreating(false)} onCreated=${() => { setCreating(false); location.href = '/'; }}/>`}`;
}

render(html`<${Stats}/>`, document.getElementById('stats'));
