// The graph page: the session tree, each session's work item, its PRs grouped by repo, their epics,
// links between issues, the board's dependencies between efforts and (off by default) who messaged whom,
// laid out by dagre. ?root=<session>
// shows one subtree. A phone gets a tree of rows instead. Live state comes from the gateway's event
// stream (/api/events); the 5 s poll of /api/sessions runs only while the stream is down.
// ?history=7d|30d|all turns History on (ended sessions from /api/history), and ?epic=<key> scopes the
// graph to one epic: /history links here with both. ?embed=1 drops the top bar, for the PM workspace's
// Graph tab, where opening a session selects it in the workspace.
import dagre from 'dagre';
import {
  html,
  render,
  useState,
  useEffect,
  useMemo,
  useRef,
  usePoll,
  TopBar,
  PageActions,
  NewSessionModal,
  Input,
  Badge,
  Button,
  Icon,
  Seg,
  SessionActions,
  Empty,
  ErrorRetry,
  Loading,
  GraphCanvas,
  GraphFilters,
  GraphDetail,
  GraphTree,
  GraphHistory,
  safeUrl,
} from 'devbox/ui';
import {
  build,
  layout,
  place,
  scopedTree,
  needsMe,
  issueLinks,
  structureKey,
  bigLanes,
  blockersOf,
  KINDS,
} from '../../ui/session/graph-model.js';
import {reduce, roster, overlay, subagents, boardDeps, boards} from '../../ui/session/graph-live.js';
import {withHistory, RANGES} from '../../ui/session/history-model.js';
import * as H from '../../ui/session/home-model.js';
import * as S from '../../ui/session/cards-model.js';
import {mountChrome} from '../../ui/app/attention-feed.js';

const C = window.DEVBOX_CONFIG;
const QUERY = new URLSearchParams(location.search);
const ROOT = QUERY.get('root') || '';
const EPIC = QUERY.get('epic') || '';
const START_RANGE = RANGES.includes(QUERY.get('history')) ? QUERY.get('history') : '';
const EMBED = QUERY.get('embed') === '1';
const viewUrl = (name) => `/view/${encodeURIComponent(name)}`;
const open = (url) => window.open(url, '_blank', 'noopener');
// A stream the gateway refused (too many open streams) is closed for good; try again after this long.
const RECONNECT_MS = 15000;
// How often the Messages layer reads the counts again while it is on.
const MESSAGES_MS = 10000;
// Every layer on, for the chips' counts.
const ALL_KINDS = Object.fromEntries(Object.keys(KINDS).map((k) => [k, true]));

/** An /api/sessions entry as a graph session: the session-card's props plus the tree link, the full
 * work-item key and its own open needs. */
function graphSession(s, sessions) {
  const shown = s.work_item_shown || {};
  const card = H.cardSession(s, sessions);
  const titles = new Map((s.pr_list || []).map((pr) => [String(pr.ref).toLowerCase(), pr.title]));
  const prs = card.prs.map((pr) => ({...pr, title: titles.get(`${pr.repo}#${pr.n}`.toLowerCase()) || undefined}));
  return {
    ...card,
    prs,
    wi: card.wi && {...card.wi, title: shown.title || undefined},
    parent: S.parentOf(s),
    parentGone: !!s.parent_gone,
    uid: s.uid || undefined,
    kind: s.kind,
    key: shown.key,
    needsOwn: s.needs_open || 0,
    links: shown.links,
    attention: s.attention || undefined,
    rollup: s.rollup || undefined,
    epic: shown.parent || undefined,
    subagents: subagents(s),
  };
}

// Matches the density breakpoint in boot.js and the home page.
function usePhone() {
  const query = '(max-width: 700px)';
  const [phone, setPhone] = useState(matchMedia(query).matches);
  useEffect(() => {
    const m = matchMedia(query),
      on = () => setPhone(m.matches);
    m.addEventListener('change', on);
    return () => m.removeEventListener('change', on);
  }, []);
  return phone;
}

/** The event stream as {rev, nodes} (null before its first snapshot), and whether it is down. EventSource
 * reconnects by itself after a dropped connection and the server answers with a fresh snapshot; a
 * refusal closes it, so that case opens a new one after RECONNECT_MS. */
function useStream() {
  const [live, setLive] = useState(null);
  const [down, setDown] = useState(typeof EventSource === 'undefined');
  useEffect(() => {
    if (typeof EventSource === 'undefined') return undefined;
    let es = null,
      timer = null,
      state = null,
      stopped = false;
    const on = (kind) => (e) => {
      let next;
      try {
        next = reduce(state, kind, JSON.parse(e.data));
      } catch (err) {
        console.error(err);
        return;
      }
      if (next !== state) {
        state = next;
        setLive(next);
        setDown(false);
      }
    };
    const connect = () => {
      es = new EventSource('/api/events');
      es.addEventListener('snapshot', on('snapshot'));
      es.addEventListener('patch', on('patch'));
      es.onerror = () => {
        setDown(true);
        if (es.readyState === EventSource.CLOSED && !stopped) timer = setTimeout(connect, RECONNECT_MS);
      };
    };
    connect();
    return () => {
      stopped = true;
      clearTimeout(timer);
      if (es) es.close();
    };
  }, []);
  return [live, down];
}

/** /api/sessions, read again when ROSTER (the sessions the stream holds) changes, and every 5 s while
 * the stream is DOWN. */
function useSessions(rosterKey, down) {
  const [state, setState] = useState({sessions: null, error: ''});
  // One counter for every read and the retry, so an older answer never lands after a newer one.
  const latest = useRef(0);
  const refresh = () => {
    const mine = ++latest.current;
    return fetch('/api/sessions')
      .then(async (r) => {
        const data = await r.json().catch(() => null);
        if (!r.ok || !Array.isArray(data)) throw new Error((data && data.error) || 'Unable to load sessions');
        if (mine === latest.current) setState({sessions: data, error: ''});
      })
      .catch((e) => {
        if (mine === latest.current) setState((s) => ({...s, error: 'Could not refresh sessions: ' + e.message}));
      });
  };
  usePoll(refresh, 5000, {enabled: down});
  useEffect(() => {
    if (!down) refresh();
  }, [rosterKey, down]);
  return [state, refresh];
}

/** The board dependencies of every session in LIST with a board widget, read again when that board's
 * rev changes: [{from, to}] session uids, the read's error, and a retry. Only work managers have a
 * board, so this is a read or two. A ticket per board drops an answer a later read superseded. */
function useDeps(list) {
  const [held, setHeld] = useState({}); // name -> {rev, deps}
  const [error, setError] = useState('');
  const [again, setAgain] = useState(0);
  const tickets = useRef(new Map());
  const wanted = boards(list);
  const sig = [...wanted]
    .map(([n, r]) => `${n}:${r}`)
    .sort()
    .join('|');
  useEffect(() => {
    for (const [name, rev] of wanted) {
      if (held[name] && held[name].rev === rev) continue;
      const mine = (tickets.current.get(name) || 0) + 1;
      tickets.current.set(name, mine);
      fetch(`/api/sessions/${encodeURIComponent(name)}/widgets/board`)
        .then(async (r) => {
          const data = await r.json().catch(() => null);
          if (!r.ok || !data) throw new Error((data && data.error) || 'HTTP ' + r.status);
          if (tickets.current.get(name) !== mine) return;
          setHeld((h) => ({...h, [name]: {rev, deps: boardDeps(data)}}));
          setError('');
        })
        .catch((e) => {
          if (tickets.current.get(name) === mine) setError(`Could not read ${name}'s board dependencies: ${e.message}`);
        });
    }
  }, [sig, again]);
  const deps = useMemo(
    () =>
      Object.entries(held)
        .filter(([n]) => wanted.has(n))
        .flatMap(([, d]) => d.deps),
    [held, sig],
  );
  return [
    deps,
    error,
    () => {
      setHeld({});
      setAgain((n) => n + 1);
    },
  ];
}

/** Who messaged whom (GET /api/messages/edges), read only while the Messages layer is ON: again when ROSTER
 * changes and every MESSAGES_MS, since no event says a message was sent. A ticket drops an answer a later
 * read, or turning the layer off, superseded. edges is null until the first answer. */
function useMessages(on, rosterKey) {
  const [state, setState] = useState({edges: null, error: ''});
  const ticket = useRef(0);
  const load = () => {
    const mine = ++ticket.current;
    if (!on) {
      setState({edges: null, error: ''});
      return Promise.resolve();
    }
    return fetch('/api/messages/edges')
      .then(async (r) => {
        const data = await r.json().catch(() => null);
        if (!r.ok || !data || !Array.isArray(data.edges)) throw new Error((data && data.error) || 'HTTP ' + r.status);
        if (mine === ticket.current) setState({edges: data.edges, error: ''});
      })
      .catch((e) => {
        if (mine === ticket.current) setState((s) => ({...s, error: 'Could not load messages: ' + e.message}));
      });
  };
  useEffect(() => {
    load();
  }, [on, rosterKey]);
  usePoll(load, MESSAGES_MS, {enabled: on});
  return [on ? state : {edges: null, error: ''}, load];
}

/** History's range ('' while off), kept in ?history= so a reload or a shared link keeps it, and the
 * range last chosen, which the chip turns back on with. */
function useRange() {
  const [range, setRange] = useState(START_RANGE);
  const last = useRef(START_RANGE || '7d');
  const change = (r) => {
    if (r) last.current = r;
    setRange(r);
    const url = new URL(location.href);
    if (r) url.searchParams.set('history', r);
    else url.searchParams.delete('history');
    history.replaceState(null, '', url);
  };
  return [range, change, last.current];
}

/** /api/history for RANGE ('' is off) and the page's epic, read again when ROSTER changes (a session
 * that ends joins it). A ticket drops an answer a later read, a range change or turning History off
 * superseded. */
function useHistory(range, rosterKey) {
  const [state, setState] = useState({data: null, error: ''});
  const ticket = useRef(0);
  const load = () => {
    const mine = ++ticket.current;
    if (!range) {
      setState({data: null, error: ''});
      return;
    }
    const q = new URLSearchParams({range});
    if (EPIC) q.set('epic', EPIC);
    fetch('/api/history?' + q)
      .then(async (r) => {
        const data = await r.json().catch(() => null);
        if (!r.ok || !data || !Array.isArray(data.epics)) throw new Error((data && data.error) || 'HTTP ' + r.status);
        if (mine === ticket.current) setState({data, error: ''});
      })
      .catch((e) => {
        if (mine === ticket.current) setState((s) => ({...s, error: 'Could not load history: ' + e.message}));
      });
  };
  useEffect(load, [range, rosterKey]);
  return [range ? state : {data: null, error: ''}, load];
}

/** Which lanes are folded: a lane too big to show whole starts folded, and its button flips it. */
function useFolds(sessions, deps) {
  const [toggled, setToggled] = useState(() => new Map());
  const big = useMemo(() => bigLanes(sessions, {root: ROOT, deps, epic: EPIC}), [sessions, deps]);
  const collapsed = new Set([...big].filter((r) => (toggled.has(r) ? toggled.get(r) : true)));
  const onToggle = (r) => setToggled((m) => new Map(m).set(r, !collapsed.has(r)));
  return {big, collapsed, onToggle};
}

/** A session's page, or for an ended one its /history entry, since a live session may hold its name now. */
const sessionUrl = (s) => (s.ended ? '/history?' + new URLSearchParams({range: 'all', q: s.name}) : viewUrl(s.name));

/** Where opening node N goes: its session's page, or the issue, epic or PR on GitHub or Jira. */
function nodeUrl(n) {
  if (n.kind === 'session') return sessionUrl(n.session);
  return safeUrl(
    (n.kind === 'wi' && n.wi.url) || (n.kind === 'epic' && n.epic.url) || (n.kind === 'pr' && n.pr.url) || '',
  );
}

/** The PM workspace this page is embedded in, when it is: same origin, so its API is reachable. */
function workspace() {
  try {
    return EMBED && window.parent !== window && window.parent.devboxWorkspace ? window.parent.devboxWorkspace : null;
  } catch {
    return null;
  }
}

/** Open live session S: in the embedding workspace, select it there (the root is the PM itself); else a new tab. */
function openSession(s) {
  const host = !s.ended && workspace();
  if (host) host.select(s.name === ROOT ? null : s.name);
  else open(sessionUrl(s));
}

const openNode = (n) => {
  if (n.kind === 'session') return openSession(n.session);
  const url = nodeUrl(n);
  if (url) open(url);
};

/** The graph of SESSIONS (graph sessions), laid out again only when its structure changes. */
function useGraph(sessions, kinds, deps, messages, collapsed) {
  const foldKey = [...collapsed].sort().join('|');
  const graph = useMemo(
    () => build(sessions, {root: ROOT, kinds, deps, messages, collapsed, epic: EPIC}),
    [sessions, kinds, deps, messages, foldKey],
  );
  const key = structureKey(graph);
  const placed = useMemo(() => layout(graph, dagre), [key]);
  return [graph, place(graph, placed)];
}

// Terminal and Open as buttons, then the shared session menu for the rest (hand off, restart, kill).
function CardActions({entry, entries, refresh, onError}) {
  if (!entry) return null;
  const terminal = `/s/${entry.port - C.portStart}/`;
  return html`
    <a class="dx-btn sm ghost" href=${terminal} target="_blank" rel="noopener">
      <${Icon} n="terminal" />
      Terminal
    </a>
    <a class="dx-btn sm" href=${viewUrl(entry.name)} target="_blank" rel="noopener">Open</a>
    <${SessionActions}
      session=${entry}
      sessions=${[...entries.values()]}
      urls=${{terminal}}
      hide=${['open', 'terminal']}
      onChanged=${refresh}
      onKilled=${refresh}
      onError=${onError}
    />
  `;
}

// On a phone the needs badge shows only its count, so the crumb keeps room for the page name.
function Crumb({needing, phone}) {
  return html`
    <a class="graph-crumb" href="/">Sessions</a>
    <${Icon} n="right" />
    <b>${ROOT ? ROOT + ' tree' : 'Graph'}</b>
    ${
      needing > 0 &&
      html`
        <${Badge} tone="waiting" icon="flag" title=${needing + ' need you'}>
          ${needing}
          <span class=${phone ? 'dx-sr' : ''}>${' '}need you</span>
        <//>
      `
    }
  `;
}

/** The sessions matching TEXT plus every ancestor of a match, so a match deeper in a tree keeps its path to the root. */
function matching(list, text) {
  if (!String(text || '').trim()) return list;
  const byName = new Map(list.map((s) => [s.name, s]));
  const keep = new Set();
  for (const s of list) {
    if (!H.matches(s, text)) continue;
    for (let at = s; at && !keep.has(at.name); at = at.parent_gone ? null : byName.get(S.parentOf(at)))
      keep.add(at.name);
  }
  return list.filter((s) => keep.has(s.name));
}

function Notices({graph, needsOnly, onNeedsOnly, onClear}) {
  if (!graph.nodes.length)
    return html`
      <${Empty}
        title="No nodes match these filters."
        action=${html`
          <${Button} size="sm" onClick=${onClear}>Clear filters<//>
        `}
      />
    `;
  if (graph.total <= graph.nodes.length) return null;
  return html`
    <${Empty}
      title=${`Showing ${graph.nodes.length} of ${graph.total.toLocaleString()} nodes.`}
      action=${
        !needsOnly &&
        html`
          <${Button} size="sm" icon="flag" onClick=${() => onNeedsOnly(true)}>Needs me only<//>
        `
      }
    />
  `;
}

/** How many nodes of each type the unfiltered graph has, for the chips: without the display cap, so a
 * type the cap pushed out still shows its count. Blocked-by and Messages count the edges they draw; Messages
 * has no count until its edges are read. */
function kindCounts(sessions, deps, messages) {
  const all = build(sessions, {root: ROOT, max: Infinity, kinds: ALL_KINDS, deps, messages, epic: EPIC});
  const counts = Object.fromEntries(Object.keys(KINDS).map((k) => [k, all.nodes.filter((n) => n.kind === k).length]));
  return {
    ...counts,
    links: all.edges.filter((e) => e.kind === 'relates' || e.kind === 'dep').length,
    messages: messages ? all.edges.filter((e) => e.kind === 'msg').length : undefined,
  };
}

const dimmer = (graph, needsOnly) => {
  const byId = new Map(graph.nodes.map((n) => [n.id, n]));
  return (id) => needsOnly && byId.has(id) && !needsMe(byId.get(id));
};

/** The scope line under the filters when ?epic= limits the graph to one epic. */
function EpicScope() {
  if (!EPIC) return null;
  const all = new URL(location.href);
  all.searchParams.delete('epic');
  return html`
    <div class="graph-scope">
      <${Icon} n="board" />
      Epic${' '}
      <span class="mono">${EPIC}</span>
      ${' '}only
      <a class="dx-btn sm ghost" href=${all.pathname + all.search}>Show everything</a>
    </div>
  `;
}

function Desktop({
  clearAll,
  graph,
  placed,
  counts,
  actions,
  kinds,
  setKinds,
  needsOnly,
  setNeedsOnly,
  selected,
  setSelected,
  fold,
  historyChip,
}) {
  const dim = dimmer(graph, needsOnly);
  return html`
    <div class="graph-desk">
      <div class="graph-main">
        <div>
          <${GraphFilters}
            kinds=${kinds}
            onKinds=${setKinds}
            counts=${counts}
            needsOnly=${needsOnly}
            onNeedsOnly=${setNeedsOnly}
            trailing=${historyChip}
          />
          <${EpicScope} />
        </div>
        <div><${Notices} graph=${graph} needsOnly=${needsOnly} onNeedsOnly=${setNeedsOnly} onClear=${clearAll} /></div>
        ${
          graph.nodes.length > 0
            ? html`
                <${GraphCanvas}
                  layout=${placed}
                  selected=${selected}
                  onSelect=${setSelected}
                  onOpen=${openNode}
                  fold=${fold}
                  dim=${dim}
                  label=${ROOT ? ROOT + ' tree' : 'Session graph'}
                />
              `
            : html`
                <div></div>
              `
        }
      </div>
      <aside class="graph-side" aria-label="Selection">
        <h2>Selected</h2>
        <${GraphDetail} graph=${graph} id=${selected} actions=${actions} />
      </aside>
    </div>
  `;
}

// The phone canvas has the same filters as the desktop, so a type hidden there can be shown again here.
function Phone({
  clearAll,
  graph,
  placed,
  sessions,
  counts,
  actions,
  kinds,
  setKinds,
  needsOnly,
  setNeedsOnly,
  selected,
  setSelected,
  fold,
  historyChip,
}) {
  const [canvas, setCanvas] = useState(false);
  if (canvas)
    return html`
      <div class="graph-phone canvas">
        <div>
          <div class="graph-back">
            <${Button} size="sm" variant="ghost" icon="list" onClick=${() => setCanvas(false)}>Show as rows<//>
          </div>
          <${GraphFilters}
            kinds=${kinds}
            onKinds=${setKinds}
            counts=${counts}
            needsOnly=${needsOnly}
            onNeedsOnly=${setNeedsOnly}
            trailing=${historyChip}
          />
          <${EpicScope} />
          <${Notices} graph=${graph} needsOnly=${needsOnly} onNeedsOnly=${setNeedsOnly} onClear=${clearAll} />
        </div>
        ${
          graph.nodes.length > 0
            ? html`
                <${GraphCanvas}
                  layout=${placed}
                  selected=${selected}
                  onSelect=${setSelected}
                  onOpen=${openNode}
                  fold=${fold}
                  dim=${dimmer(graph, needsOnly)}
                />
              `
            : html`
                <div></div>
              `
        }
        ${
          selected &&
          html`
            <div class="graph-pick" role="region" aria-label="Selection">
              <${GraphDetail} graph=${graph} id=${selected} actions=${actions} />
            </div>
          `
        }
      </div>
    `;
  return html`
    <div class="graph-phone">
      <div class="graph-tools">
        <${Button} size="sm" variant="ghost" icon="graph" onClick=${() => setCanvas(true)}>Open graph<//>
        ${historyChip}
      </div>
      <${EpicScope} />
      <${GraphTree} rows=${graph.rows} links=${issueLinks(graph)} blockers=${blockersOf(graph)} onOpen=${openSession} />
    </div>
  `;
}

/** Ended sessions matching the filter TEXT, by name, title or work item. */
const endedMatch = (s, text) =>
  !String(text || '').trim() ||
  [s.name, s.title, s.key].some((v) =>
    String(v || '')
      .toLowerCase()
      .includes(text.trim().toLowerCase()),
  );

function Body({state, list, refresh, phone, filter, onClearText, rosterKey}) {
  const [range, setRange, lastRange] = useRange();
  const [past, retryPast] = useHistory(range, rosterKey);
  const [kinds, setKinds] = useState(KINDS);
  const [needsOnly, setNeedsOnly] = useState(false);
  const [selected, setSelected] = useState(null);
  const [problem, setProblem] = useState('');
  const shown = useMemo(() => matching(list, filter), [list, filter]);
  const sessions = useMemo(() => {
    const live = shown.map((s) => graphSession(s, list));
    return past.data ? withHistory(live, past.data).filter((s) => !s.ended || endedMatch(s, filter)) : live;
  }, [shown, past.data]);
  const entries = useMemo(() => new Map(list.map((s) => [s.name, s])), [list]);
  const [deps, depsError, retryDeps] = useDeps(list);
  const [messages, retryMessages] = useMessages(kinds.messages, rosterKey);
  const counts = useMemo(() => kindCounts(sessions, deps, messages.edges), [sessions, deps, messages.edges]);
  const fold = useFolds(sessions, deps);
  const [graph, placed] = useGraph(sessions, kinds, deps, messages.edges, fold.collapsed);
  if (state.sessions === null)
    return state.error
      ? html`
          <${ErrorRetry} text=${state.error} onRetry=${refresh} />
        `
      : html`
          <${Loading} />
        `;
  if (ROOT && !list.some((s) => s.name === ROOT))
    return html`
      <${Empty}
        big
        title=${`No session named ${ROOT}.`}
        hint="It may have ended."
        action=${html`
          <a class="dx-btn sm" href="/graph">Show every session</a>
        `}
      />
    `;
  if (!list.length)
    return html`
      <${Empty} big title="No registered sessions" hint="New session on the home page starts one." />
    `;
  const actions = (s) =>
    s.ended
      ? undefined
      : html`
          <${CardActions} entry=${entries.get(s.name)} entries=${entries} refresh=${refresh} onError=${setProblem} />
        `;
  const clearAll = () => {
    setKinds(KINDS);
    setNeedsOnly(false);
    onClearText();
  };
  const historyChip = html`
    <${GraphHistory} range=${range} onRange=${setRange} last=${lastRange} />
  `;
  const props = {
    clearAll,
    graph: {...graph, rows: scopedTree(sessions, {root: ROOT, epic: EPIC})},
    placed,
    sessions,
    counts,
    actions,
    kinds,
    setKinds,
    needsOnly,
    setNeedsOnly,
    selected,
    setSelected,
    fold,
    historyChip,
  };
  return html`
    <div class="graph-body">
      <div>
        ${
          state.error &&
          html`
            <${ErrorRetry} text=${state.error} onRetry=${refresh} />
          `
        }${
          problem &&
          html`
            <${Empty} err title=${problem} />
          `
        }
        ${
          depsError &&
          html`
            <${ErrorRetry} text=${depsError} onRetry=${retryDeps} />
          `
        }${
          past.error &&
          html`
            <${ErrorRetry} text=${past.error} onRetry=${retryPast} />
          `
        }
        ${
          messages.error &&
          html`
            <${ErrorRetry} text=${messages.error} onRetry=${retryMessages} />
          `
        }
      </div>
      ${
        phone
          ? html`
              <${Phone} ...${props} />
            `
          : html`
              <${Desktop} ...${props} />
            `
      }
    </div>
  `;
}

/** /api/sessions with each entry's live fields from the stream laid over it. While the stream is down
 * its nodes are stale, so the polled entries stand alone. */
function useLiveSessions() {
  const [live, down] = useStream();
  const nodes = live && !down ? live.nodes : null;
  const [state, refresh] = useSessions(roster(live && live.nodes), down);
  const list = useMemo(
    () => (state.sessions || []).map((e) => (nodes ? overlay(e, nodes[e.name]) : e)),
    [state.sessions, nodes],
  );
  return [state, list, refresh, roster(state.sessions || [])];
}

// Who needs you, for the crumb: a session at the needs level, or one with open needs before attention arrives.
const needsYou = (s) => (s.attention ? s.attention.level === 'needs' : s.status === 'waiting') || s.needs_open > 0;

function Graph() {
  const [state, list, refresh, rosterKey] = useLiveSessions();
  const [filter, setFilter] = useState('');
  const [creating, setCreating] = useState(false);
  const phone = usePhone();
  const needing = list.filter(needsYou).length;
  if (EMBED)
    return html`
      <${Body}
        state=${state}
        list=${list}
        refresh=${refresh}
        rosterKey=${rosterKey}
        phone=${phone}
        filter=""
        onClearText=${() => {}}
      />
    `;
  return html`
    <${TopBar}
      crumb=${html`
        <${Crumb} needing=${needing} phone=${phone} />
      `}
    >
      <span class="tgrp">
        <${Seg}
          size="sm"
          label="View"
          options=${['List', 'Graph']}
          value="Graph"
          onChange=${(v) => {
            if (v === 'List') location.href = '/';
          }}
        />
        <${Input}
          id="graph-filter"
          label="Filter sessions"
          placeholder="Filter by title, issue or repo"
          value=${filter}
          onInput=${setFilter}
        />
        <a class="dx-btn sm ghost" href="/history">
          <${Icon} n="clock" />
          History
        </a>
        <${PageActions} onNew=${() => setCreating(true)} />
      </span>
    <//>
    <${Body}
      state=${state}
      list=${list}
      refresh=${refresh}
      rosterKey=${rosterKey}
      phone=${phone}
      filter=${filter}
      onClearText=${() => setFilter('')}
    />
    ${
      creating &&
      html`
        <${NewSessionModal}
          onClose=${() => setCreating(false)}
          onCreated=${() => {
            setCreating(false);
            refresh();
          }}
        />
      `
    }
  `;
}

document.getElementById('graph').classList.toggle('embed', EMBED);
render(
  html`
    <${Graph} />
  `,
  document.getElementById('graph'),
);
mountChrome();
