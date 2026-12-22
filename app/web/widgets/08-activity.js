// Activity: what happened in this session. The journal (decisions, fixes, PRs, hand-offs …, written
// with `devbox journal add` and kept live for PRs by devbox) shows curated by default; the System
// chip adds the raw event log (user actions, membership, prompts, PR changes) that the Timeline
// widget used to show. It reads only while unfolded: folding drops the journal watch and the
// event poll, so a folded Activity makes no requests.
import {html, useState, useEffect, useRef, ActivityFeed} from 'devbox/ui';
// Relative, so it resolves under the same release-tagged URL as devbox/ui's own import of it.
import {TYPES, AUTHORS, activityRows, chipTypes} from '../ui/activity-model.js';

const EVENTS_MS = 10000;
// Every retained entry (the log is capped at 1 MB), not the newest 200: the filters run here, so a
// run of progress entries must not push older decisions and PRs out of Curated.
const JOURNAL = '/widgets/journal?limit=0';
const failure = (what, r) => 'Could not load ' + what + ': ' + ((r.data && r.data.error) || r.status);

// A stored filter, or FALLBACK when it is missing or no longer valid.
function stored(prefs, key, valid, fallback) {
  const v = prefs.get(key, fallback);
  return valid(v) ? v : fallback;
}

// useState kept in ctx.prefs under KEY.
function usePref(prefs, key, valid, fallback) {
  const [value, setValue] = useState(() => stored(prefs, key, valid, fallback));
  return [value, (v) => { prefs.set(key, v); setValue(v); }];
}

// GET PATH through ctx.api; a network error reads as a failed response.
async function get(ctx, path) {
  try { return await ctx.api(path); } catch (e) { return {ok: false, status: 0, data: {error: 'could not reach devbox'}}; }
}

// The journal's entries, reloaded on each change while OPEN. A response older than the one
// already shown is dropped.
function useJournal(ctx, open) {
  const [entries, setEntries] = useState(null);
  const [error, setError] = useState(null);
  const latest = useRef(0);
  const load = async () => {
    const ticket = ++latest.current;
    const r = await get(ctx, JOURNAL);
    if (ticket !== latest.current) return;
    if (r.ok && r.data && Array.isArray(r.data.items)) { setEntries(r.data.items); setError(null); } else setError(failure('the journal', r));
  };
  useEffect(() => (open ? ctx.watchWidget('journal', load) : undefined), [open]);
  return {entries, error, reload: load};
}

// The event log, polled while OPEN and the System chip is on.
function useEvents(ctx, on) {
  const [events, setEvents] = useState([]);
  const [error, setError] = useState(null);
  const load = async () => {
    const r = await get(ctx, '/events?limit=200');
    if (r.ok && r.data && Array.isArray(r.data.events)) { setEvents(r.data.events); setError(null); } else setError(failure('events', r));
  };
  useEffect(() => (on ? ctx.poll(load, EVENTS_MS) : undefined), [on]);
  return {events, error: on ? error : null, reload: load};
}

const validView = (v) => v === 'curated' || v === 'all' || TYPES.includes(v);

function Activity({ctx, open, setBadge}) {
  const [view, setView] = usePref(ctx.prefs, 'activityView', validView, 'curated');
  const [system, setSystem] = usePref(ctx.prefs, 'activitySystem', (v) => typeof v === 'boolean', false);
  const [author, setAuthor] = usePref(ctx.prefs, 'activityAuthor', (v) => AUTHORS.includes(v), 'all');
  const [query, setQuery] = useState('');
  const journal = useJournal(ctx, open);
  const log = useEvents(ctx, open && system);
  useEffect(() => setBadge(journal.entries ? journal.entries.length : null), [journal.entries]);

  const entries = journal.entries;
  const rows = entries && activityRows({entries, events: log.events, view, system, author, query});
  const error = journal.error || log.error;
  // A folded shell keeps its body mounted, so the error line's countdown would keep calling this.
  const retry = () => {
    if (!open || document.hidden) return;
    journal.reload();
    if (system) log.reload();
  };
  return html`<${ActivityFeed} rows=${rows} total=${entries ? entries.length : 0} error=${error} onRetry=${retry} chips=${chipTypes(entries, view)}
    view=${view} onView=${setView} system=${system} onSystem=${setSystem} author=${author} onAuthor=${setAuthor} query=${query} onQuery=${setQuery}/>`;
}

devbox.registerWidget({id: 'activity', title: 'Activity', order: 8, component: Activity});
