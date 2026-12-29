// The stats page: sessions, estimated cost, reliability, latency and feature use over 7, 30 or 90 UTC days,
// for this install, one that pushes to it, or all of them, from GET /api/stats (the numbers `devbox stats`
// prints). ?range= and ?install= keep the view in the URL.
import {
  html,
  render,
  useState,
  useEffect,
  useRef,
  TopBar,
  PageActions,
  NewSessionModal,
  Seg,
  Select,
  Icon,
  Stat,
  StatGroup,
  BarList,
  DayBars,
  Empty,
  ErrorRetry,
  Button,
  Loading,
  registry,
} from 'devbox/ui';
import * as M from '../../ui/session/stats-model.js';

const QUERY = new URLSearchParams(location.search);

/** One /api/stats read per range and install, the newest winning: a ticket drops an answer that a later one
 *  superseded. `installs` keeps the last list the server sent, so the selector doesn't empty on a reload. */
function useStats(range, install) {
  const [state, setState] = useState({data: null, installs: [], error: '', notFound: false, loading: true});
  const ticket = useRef(0);
  const load = () => {
    const mine = ++ticket.current;
    setState((s) => ({...s, loading: true}));
    fetch('/api/stats?' + new URLSearchParams({since: M.sinceOf(range), install}))
      .then(async (r) => {
        const data = await r.json().catch(() => null);
        if (r.status === 404) {
          const e = new Error((data && data.error) || 'no such install');
          e.notFound = true;
          throw e;
        }
        if (!r.ok || !data || !data.summary) throw new Error((data && data.error) || 'HTTP ' + r.status);
        if (mine === ticket.current)
          setState({data, installs: data.installs || [], error: '', notFound: false, loading: false});
      })
      .catch((e) => {
        if (mine === ticket.current)
          setState((s) => ({
            ...s,
            data: e.notFound ? null : s.data,
            notFound: !!e.notFound,
            error: 'Could not load stats: ' + e.message,
            loading: false,
          }));
      });
  };
  useEffect(load, [range, install]);
  return [state, load];
}

function keepInUrl(range, install) {
  const url = new URL(location.href);
  url.searchParams.set('range', range);
  url.searchParams.set('install', install);
  history.replaceState(null, '', url);
}

const tiles = (items) =>
  items.map(
    (t) => html`
      <${Stat} key=${t.label} label=${t.label} value=${t.value} hint=${t.hint} />
    `,
  );

function Sessions({s, Shell, open}) {
  return html`
    <${Shell} title="Sessions" heading=${2}>
      <div class="stats-body">
        <div class="stats-pair">
          <${DayBars} label="Sessions ended per day" days=${M.days(s.per_day, 'sessions', undefined, open)} />
          <${DayBars} label="PRs merged per day" days=${M.days(s.per_day, 'prs_merged', undefined, open)} />
        </div>
        <div class="stats-pair">
          <${BarList} label="Sessions by agent" rows=${M.breakdown(s.sessions.by_agent)} />
          <${BarList} label="Sessions by environment" rows=${M.breakdown(s.sessions.by_env_type)} />
        </div>
        <${BarList}
          label="Sessions by model family and effort"
          rows=${M.pairs(s.sessions.by_family_effort)}
          empty="No session reported a model family."
        />
        <${BarList} label="Top skills" rows=${M.topRows(s.skills)} empty="No skill was used in this range." />
      </div>
    <//>
  `;
}

function Cost({s, Shell, open}) {
  return html`
    <${Shell} title="Estimated cost" heading=${2}>
      <div class="stats-body">
        <div class="stats-pair">
          <${DayBars} label="Cost per day" days=${M.days(s.per_day, 'cost_usd', M.usd, open)} />
          <${DayBars} label="Cost per merged PR, by day" days=${M.costPerPrDays(s.per_day, open)} />
        </div>
        <${BarList} label="Cost by model family" rows=${M.families(s.cost)} empty="No spend in this range." />
        <${BarList}
          label="Cost by model family and role (PM or worker)"
          rows=${M.pairs(s.cost.by_family_role, M.usd)}
          empty="No spend in this range."
        />
        <${BarList} label="Cost by role" rows=${M.breakdown(s.cost.by_role, M.usd)} empty="No spend in this range." />
      </div>
    <//>
  `;
}

function Failures({rel}) {
  const tools = rel.tool_failures || {};
  const refused = rel.tool_refusals || {};
  return html`
    <div class="stats-pair">
      <${BarList}
        label="Stop failures by API error"
        rows=${M.breakdown(rel.stop_failures)}
        empty="No stop failure in this range."
      />
      <${BarList}
        label="devbox exceptions by source and type"
        rows=${M.pairs(rel.exceptions)}
        empty="devbox raised none in this range."
      />
    </div>
    <div class="stats-pair">
      <${BarList}
        label="Tool failures by tool"
        rows=${M.breakdown(tools.by_tool)}
        empty="No tool call failed in this range."
      />
      <${BarList}
        label="Tool failures by cause"
        rows=${M.breakdown(tools.by_cause)}
        empty="No tool call failed in this range."
      />
    </div>
    <${BarList}
      label="Refused tool calls by tool"
      rows=${M.breakdown(refused.by_tool)}
      empty="Auto mode refused no tool call in this range."
    />
  `;
}

function Reliability({s, Shell}) {
  const rel = s.reliability;
  return html`
    <${Shell} title="Reliability" heading=${2}>
      <div class="stats-body">
        <${BarList} label="Per 100 ended sessions (count)" rows=${M.reliability(rel)} />
        <${Failures} rel=${rel} />
        <${BarList}
          label="Events per 100 sessions, by devbox version (count)"
          rows=${M.versions(rel.by_version)}
          empty="No version reported yet."
        />
      </div>
    <//>
  `;
}

function Performance({s, Shell}) {
  return html`
    <${Shell} title="Latency" heading=${2}>
      <div class="stats-body">
        <${StatGroup} label="Status tick">${tiles(M.tick(s.reliability))}<//>
        <div class="stats-pair">
          <${BarList} label="Spawn time by environment" rows=${M.latency(s.perf.spawn)} empty="No spawn was timed." />
          <${BarList}
            label="Terminal switch time by environment"
            rows=${M.latency(s.perf.terminal_switch)}
            empty="No switch was timed."
          />
        </div>
      </div>
    <//>
  `;
}

function Usage({s, Shell}) {
  return html`
    <${Shell} title="Feature use" heading=${2}>
      <div class="stats-body">
        <${BarList} label="Dashboard features" rows=${M.topRows(s.usage.ui)} empty="None used in this range." />
        <${BarList} label="CLI commands" rows=${M.topRows(s.usage.cli)} empty="None run in this range." />
        <${BarList} label="MCP tools" rows=${M.topRows(s.usage.mcp)} empty="None called in this range." />
      </div>
    <//>
  `;
}

function Report({state, retry, range, install, onThis}) {
  if (state.notFound)
    return html`
      <${Empty}
        err
        title=${state.error}
        action=${html`
          <${Button} size="sm" onClick=${onThis}>Back to this install<//>
        `}
      />
    `;
  if (state.error && !state.data)
    return html`
      <${ErrorRetry} text=${state.error} onRetry=${retry} />
    `;
  if (!state.data)
    return html`
      <${Loading} rows=${4} />
    `;
  const s = state.data.summary;
  const Shell = registry.get('widget-shell');
  const open = M.openDay(state.data.days);
  const sum = html`
    <div class="stats-sum" aria-live="polite">${M.summaryLine(range, install)} ${M.openNote(open)}</div>
  `;
  if (M.isEmpty(s))
    return html`
      ${sum}
      <${Empty} big title="No session ended and nothing was spent in this range." hint="Try a longer range." />
    `;
  return html`
    ${
      state.error &&
      html`
        <${ErrorRetry} text=${state.error} onRetry=${retry} />
      `
    }${sum}
    <${StatGroup} label="Totals">${tiles(M.headline(s))}<//>
    <${Sessions} s=${s} Shell=${Shell} open=${open} />
    <${Cost} s=${s} Shell=${Shell} open=${open} />
    <${Reliability} s=${s} Shell=${Shell} />
    <${Performance} s=${s} Shell=${Shell} />
    <${Usage} s=${s} Shell=${Shell} />
  `;
}

function Stats() {
  const [range, setRange] = useState(M.RANGES.includes(QUERY.get('range')) ? QUERY.get('range') : M.RANGES[0]);
  const [install, setInstall] = useState(QUERY.get('install') || M.THIS);
  const [creating, setCreating] = useState(false);
  const [state, retry] = useStats(range, install);
  useEffect(() => keepInUrl(range, install), [range, install]);
  const options = M.installOptions(state.installs);
  if (!options.some((o) => o.value === install)) options.push({value: install, label: install});
  return html`
    <${TopBar}
      crumb=${html`
        <a class="stats-crumb" href="/">Sessions</a>
        <${Icon} n="right" />
        <b>Stats</b>
      `}
    >
      <span class="tgrp">
        <a class="dx-btn sm ghost" href="/history">
          <${Icon} n="clock" />
          History
        </a>
        <${PageActions} onNew=${() => setCreating(true)} />
      </span>
    <//>
    <main class="stats-main">
      <div class="stats-tools">
        <${Seg} size="sm" label="Range" options=${M.RANGES} value=${range} onChange=${setRange} />
        <${Select} label="Install" options=${options} value=${install} onChange=${setInstall} />
      </div>
      <${Report} state=${state} retry=${retry} range=${range} install=${install} onThis=${() => setInstall(M.THIS)} />
    </main>
    ${
      creating &&
      html`
        <${NewSessionModal}
          onClose=${() => setCreating(false)}
          onCreated=${() => {
            setCreating(false);
            location.href = '/';
          }}
        />
      `
    }
  `;
}

render(
  html`
    <${Stats} />
  `,
  document.getElementById('stats'),
);
