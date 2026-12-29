// The history page: every session that ended in a range (7d, 30d or all), grouped by epic and then PM,
// with its work item, PR outcomes and how long it ran, from GET /api/history. Search matches a session
// name, issue or PR. Each epic links to /graph with History on, scoped to that epic.
// ?range= and ?q= keep the view in the URL.
import {
  html,
  render,
  useState,
  useEffect,
  useRef,
  TopBar,
  PageActions,
  NewSessionModal,
  Input,
  Seg,
  Section,
  List,
  ListGroup,
  Row,
  Badge,
  WorkItem,
  Icon,
  Empty,
  ErrorRetry,
  Loading,
  registry,
} from 'devbox/ui';
import {RANGES, row, pmHead, graphUrl} from '../../ui/session/history-model.js';
import {age} from '../../ui/session/home-model.js';

const QUERY = new URLSearchParams(location.search);
// Typing waits this long for a pause before it searches.
const SEARCH_MS = 250;

/** One /api/history read per range and search, the newest winning: a ticket drops an answer that a later
 * range or search superseded. */
function useHistory(range, q) {
  const [state, setState] = useState({data: null, error: '', loading: true});
  const ticket = useRef(0);
  const load = () => {
    const mine = ++ticket.current;
    setState((s) => ({...s, loading: true}));
    const params = new URLSearchParams({range});
    if (q.trim()) params.set('q', q.trim());
    fetch('/api/history?' + params)
      .then(async (r) => {
        const data = await r.json().catch(() => null);
        if (!r.ok || !data || !Array.isArray(data.epics)) throw new Error((data && data.error) || 'HTTP ' + r.status);
        if (mine === ticket.current) setState({data, error: '', loading: false});
      })
      .catch((e) => {
        if (mine === ticket.current)
          setState((s) => ({...s, error: 'Could not load history: ' + e.message, loading: false}));
      });
  };
  useEffect(load, [range, q]);
  return [state, load];
}

/** TEXT once it has stopped changing for SEARCH_MS. */
function useSettled(text) {
  const [settled, setSettled] = useState(text);
  useEffect(() => {
    const t = setTimeout(() => setSettled(text), SEARCH_MS);
    return () => clearTimeout(t);
  }, [text]);
  return settled;
}

function keepInUrl(range, q) {
  const url = new URL(location.href);
  url.searchParams.set('range', range);
  if (q.trim()) url.searchParams.set('q', q.trim());
  else url.searchParams.delete('q');
  history.replaceState(null, '', url);
}

function HistoryRow({e}) {
  const r = row(e);
  const PRPill = registry.get('pr-badge');
  return html`
    <${Row}
      lead=${html`
        <${Icon} n=${r.pm ? 'board' : 'terminal'} />
      `}
      title=${html`
        <b class="mono">${r.name}</b>
        ${
          r.title &&
          html`
            ${' '}${r.title}
          `
        }
      `}
      meta=${html`
        ${
          r.pm &&
          html`
            <${Badge} tone="accent">PM<//>
          `
        }${
          r.wi &&
          html`
            <${WorkItem} wi=${r.wi} />
          `
        }${
          r.closed
            ? html`
                <${Badge} tone="done" icon="check">closed<//>
              `
            : null
        }
        ${r.prs.map(
          (pr) => html`
            <${PRPill} key=${pr.repo + pr.n} pr=${pr} />
          `,
        )}${
          r.ran &&
          html`
            <span title="How long it ran">ran ${r.ran}</span>
          `
        }
        ${
          r.endedAt &&
          html`
            <span>ended ${age(r.endedAt, Date.now())} ago</span>
          `
        }
      `}
    />
  `;
}

/** A PM's group: the PM's own entry first when it ended, then the sessions that ran under it. */
function PmGroup({group}) {
  const head = pmHead(group.pm);
  const own = group.pm && group.pm.archive ? [group.pm] : [];
  return html`
    <${ListGroup} label=${head.state ? `${head.name} · ${head.state}` : head.name}>
      ${[...own, ...group.sessions].map(
        (e) => html`
          <${HistoryRow} key=${e.archive} e=${e} />
        `,
      )}
    <//>
  `;
}

function EpicGroup({group, range}) {
  const epic = group.epic;
  const count = group.pms.reduce((n, p) => n + p.sessions.length + (p.pm && p.pm.archive ? 1 : 0), 0);
  const title = epic
    ? html`
        <span class="mono">${epic.key}</span>
        ${
          epic.title &&
          html`
            ${' '}${epic.title}
          `
        }
      `
    : 'No epic';
  const badge = html`
    <${Badge}>${count}<//>
    ${
      epic &&
      html`
        ${' '}
        <a class="dx-btn sm ghost" href=${graphUrl(epic, range)}>
          <${Icon} n="graph" />
          Graph
        </a>
      `
    }
  `;
  return html`
    <${Section} title=${title} badge=${badge} heading=${2}>
      <${List}>
        ${group.pms.map(
          (p, i) => html`
            <${PmGroup} key=${(p.pm && (p.pm.uid || p.pm.archive)) || i} group=${p} />
          `,
        )}
      <//>
    <//>
  `;
}

function Results({state, retry, range, q}) {
  if (state.error && !state.data)
    return html`
      <${ErrorRetry} text=${state.error} onRetry=${retry} />
    `;
  if (!state.data)
    return html`
      <${Loading} rows=${3} />
    `;
  const {epics, total, truncated} = state.data;
  if (!epics.length)
    return html`
      <${Empty}
        big
        title=${q.trim() ? 'Nothing that ended matches that.' : 'No session ended in this range.'}
        hint="Try a longer range."
      />
    `;
  return html`
    ${
      state.error &&
      html`
        <${ErrorRetry} text=${state.error} onRetry=${retry} />
      `
    }
    <div class="history-sum" aria-live="polite">
      ${truncated ? `The newest 500 of ${total.toLocaleString()} sessions.` : `${total.toLocaleString()} ${total === 1 ? 'session' : 'sessions'}.`}
    </div>
    ${epics.map(
      (g, i) => html`
        <${EpicGroup} key=${(g.epic && g.epic.key) || 'none-' + i} group=${g} range=${range} />
      `,
    )}
  `;
}

function History() {
  const [range, setRange] = useState(RANGES.includes(QUERY.get('range')) ? QUERY.get('range') : '7d');
  const [text, setText] = useState(QUERY.get('q') || '');
  const [creating, setCreating] = useState(false);
  const q = useSettled(text);
  const [state, retry] = useHistory(range, q);
  useEffect(() => keepInUrl(range, q), [range, q]);
  return html`
    <${TopBar}
      crumb=${html`
        <a class="history-crumb" href="/">Sessions</a>
        <${Icon} n="right" />
        <b>History</b>
      `}
    >
      <span class="tgrp">
        <a class="dx-btn sm ghost" href="/graph">
          <${Icon} n="graph" />
          Graph
        </a>
        <${PageActions} onNew=${() => setCreating(true)} />
      </span>
    <//>
    <main class="history-main">
      <div class="history-tools">
        <${Seg} size="sm" label="Range" options=${RANGES} value=${range} onChange=${setRange} />
        <span class="grow"></span>
        <${Input}
          id="history-q"
          label="Search history"
          placeholder="Session, issue or PR"
          value=${text}
          onInput=${setText}
        />
      </div>
      <${Results} state=${state} retry=${retry} range=${range} q=${q} />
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
    <${History} />
  `,
  document.getElementById('history'),
);
