// Activity: what happened in this session. The journal (decisions, fixes, PRs, hand-offs …, written
// with `devbox journal add` and kept live for PRs by devbox) shows curated by default; the System
// chip adds the raw event log (user actions, membership, prompts, PR changes) that the Timeline
// widget used to show. The hand-off status block sits on top and the user adds entries at the
// foot. A session with children can widen it to its subtree's curated outcomes or every entry
// below it. It reads only while unfolded: folding drops every watch and poll, so a folded
// Activity makes no requests.
import {html, useState, useEffect, useRef, ActivityFeed} from 'devbox/ui';
// Relative, so it resolves under the same release-tagged URL as devbox/ui's own import of it.
import {
  TYPES,
  AUTHORS,
  SCOPES,
  activityRows,
  chipTypes,
  scopePath,
  merge,
  hasChildren,
  treeRevs,
  addFields,
} from '../ui/widgets/activity/activity-model.js';

const EVENTS_MS = 10000;
// The tree is polled for whether this session has children, and, in a subtree scope, for the
// journal revs that say when to reload.
const TREE_MS = 20000;
const TREE_SUBTREE_MS = 4000;
const STATUS_RETRY_MS = 10000;
const CLOCK_MS = 60000;
const failure = (what, r) => 'Could not load ' + what + ': ' + ((r.data && r.data.error) || r.status);

// A stored filter, or FALLBACK when it is missing or no longer valid.
function stored(prefs, key, valid, fallback) {
  const v = prefs.get(key, fallback);
  return valid(v) ? v : fallback;
}

// useState kept in ctx.prefs under KEY.
function usePref(prefs, key, valid, fallback) {
  const [value, setValue] = useState(() => stored(prefs, key, valid, fallback));
  return [
    value,
    (v) => {
      prefs.set(key, v);
      setValue(v);
    },
  ];
}

// PATH through ctx.api; a network error reads as a failed response.
async function call(ctx, path, opts) {
  try {
    return await ctx.api(path, opts);
  } catch (e) {
    return {ok: false, status: 0, data: {error: 'could not reach devbox'}};
  }
}
const get = (ctx, path) => call(ctx, path);
const items = (r) => (r && r.ok && r.data && Array.isArray(r.data.items) ? r.data.items : null);

// The journal's entries for SCOPE (mine, or merged with a subtree read), reloaded on each change
// while OPEN. A response older than the one already shown is dropped, and so is a load still
// running when its effect ends (a fold or a scope change): it never starts its second read.
function useJournal(ctx, open, scope) {
  const [entries, setEntries] = useState(null);
  const [error, setError] = useState(null);
  const latest = useRef(0);
  const load = async () => {
    const ticket = ++latest.current;
    const current = () => ticket === latest.current;
    const own = await get(ctx, scopePath('mine'));
    const tree = scope === 'mine' || !current() ? null : await get(ctx, scopePath(scope));
    if (!current()) return;
    const failed = [own, tree].find((r) => r && !items(r));
    if (failed) {
      setError(failure('the journal', failed));
      return;
    }
    setEntries(tree ? merge(items(own), items(tree)) : items(own));
    setError(null);
  };
  useEffect(() => {
    if (!open) return undefined;
    const off = ctx.watchWidget('journal', load);
    return () => {
      latest.current++;
      off();
    };
  }, [open, scope]);
  return {entries, error, reload: load};
}

// The hand-off status block, while OPEN. The watch calls back only when the rev moves, so a failed
// read retries on its own; a superseded or post-fold response is dropped.
function useStatus(ctx, open) {
  const [status, setStatus] = useState(null);
  const latest = useRef(0);
  const retry = useRef(null);
  const load = async () => {
    clearTimeout(retry.current);
    const ticket = ++latest.current;
    const found = items(await get(ctx, '/widgets/status'));
    if (ticket !== latest.current) return;
    if (found) setStatus(found.find((i) => i.id === 'status') || null);
    else retry.current = setTimeout(load, STATUS_RETRY_MS);
  };
  useEffect(() => {
    if (!open) return undefined;
    const off = ctx.watchWidget('status', load);
    return () => {
      latest.current++;
      clearTimeout(retry.current);
      off();
    };
  }, [open]);
  return status;
}

// Whether the session has children (to SETCHILDREN), polled while OPEN. In a subtree SCOPE, RELOAD
// runs when a journal anywhere below moves (the tree's widget revs).
// A response that lands after its effect ended (a scope change or a fold) is dropped, so it never
// reloads with the old scope.
function useTree(ctx, open, scope, reload, setChildren) {
  const sig = useRef('');
  const load = async (live) => {
    const r = await get(ctx, '/tree?depth=10');
    const nodes = live() && r.ok && r.data && r.data.nodes;
    if (!nodes) return;
    setChildren(hasChildren(nodes, ctx.session));
    const next = treeRevs(nodes, ctx.session);
    if (scope !== 'mine' && sig.current && next !== sig.current) reload();
    sig.current = next;
  };
  useEffect(() => {
    if (!open) return undefined;
    let live = true;
    const stop = ctx.poll(() => load(() => live), scope === 'mine' ? TREE_MS : TREE_SUBTREE_MS);
    return () => {
      live = false;
      stop();
    };
  }, [open, scope]);
}

// Adds the user's entry; resolves to an error message, or null.
async function addEntry(ctx, type, text) {
  const fields = addFields(type, text);
  if (!fields) return 'Write something to add.';
  const r = await call(ctx, '/widgets/journal', {method: 'PATCH', body: {ops: [{op: 'add', fields}]}});
  return r.ok ? null : 'Could not add: ' + ((r.data && r.data.error) || r.status);
}

// The event log, polled while OPEN and the System chip is on.
function useEvents(ctx, on) {
  const [events, setEvents] = useState(null);
  const [error, setError] = useState(null);
  const latest = useRef(0);
  // Like useJournal, a superseded response, or one landing after the poll stopped, is dropped.
  const load = async () => {
    const ticket = ++latest.current;
    const r = await get(ctx, '/events?limit=200');
    if (ticket !== latest.current) return;
    if (r.ok && r.data && Array.isArray(r.data.events)) {
      setEvents(r.data.events);
      setError(null);
    } else setError(failure('events', r));
  };
  useEffect(() => {
    if (!on) return undefined;
    const stop = ctx.poll(load, EVENTS_MS);
    return () => {
      latest.current++;
      stop();
    };
  }, [on]);
  return {events, error: on ? error : null, reload: load};
}

// The time, advanced every minute while OPEN, so the hand-off age and the day headers move on in an
// idle session.
function useClock(ctx, open) {
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => (open ? ctx.poll(() => setNow(Date.now() / 1000), CLOCK_MS) : undefined), [open]);
  return now;
}

const validView = (v) => v === 'curated' || v === 'all' || TYPES.includes(v);

function Activity({ctx, open, setBadge}) {
  const [view, setView] = usePref(ctx.prefs, 'activityView', validView, 'curated');
  const [system, setSystem] = usePref(ctx.prefs, 'activitySystem', (v) => typeof v === 'boolean', false);
  const [author, setAuthor] = usePref(ctx.prefs, 'activityAuthor', (v) => AUTHORS.includes(v), 'all');
  const [storedScope, setScope] = usePref(ctx.prefs, 'activityScope', (v) => SCOPES.includes(v), 'curated');
  const [query, setQuery] = useState('');
  // A session without children reads only its own journal, whatever scope was stored.
  const [children, setChildren] = useState(false);
  const scope = children ? storedScope : 'mine';
  const journal = useJournal(ctx, open, scope);
  // The current scope's reload, for an add that finishes after the scope changed; nothing while
  // folded, so an add that finishes after a fold makes no requests.
  const reload = useRef(journal.reload);
  reload.current = open ? journal.reload : () => {};
  useTree(ctx, open, scope, journal.reload, setChildren);
  const status = useStatus(ctx, open);
  const log = useEvents(ctx, open && system);
  const now = useClock(ctx, open);
  useEffect(() => setBadge(journal.entries ? journal.entries.length : null), [journal.entries]);

  const entries = journal.entries;
  // Rows as soon as either source has loaded, so a failed or slow journal never hides the System
  // events; its error still shows above them.
  const loaded = entries || (system && log.events);
  const rows = loaded
    ? activityRows({entries: entries || [], events: log.events || [], view, system, author, query})
    : null;
  const error = journal.error || log.error;
  // A folded shell keeps its body mounted, so the error line's countdown would keep calling this.
  const retry = () => {
    if (!open || document.hidden) return;
    journal.reload();
    if (system) log.reload();
  };
  return html`
    <${ActivityFeed}
      rows=${rows}
      total=${entries ? entries.length : 0}
      error=${error}
      onRetry=${retry}
      chips=${chipTypes(entries, view)}
      view=${view}
      onView=${setView}
      system=${system}
      onSystem=${setSystem}
      author=${author}
      onAuthor=${setAuthor}
      query=${query}
      onQuery=${setQuery}
      now=${now}
      status=${status}
      scope=${children ? scope : null}
      onScope=${setScope}
      onAdd=${async (type, text) => {
        const failed = await addEntry(ctx, type, text);
        if (!failed) reload.current();
        return failed;
      }}
    />
  `;
}

devbox.registerWidget({id: 'activity', title: 'Activity', order: 8, component: Activity});
