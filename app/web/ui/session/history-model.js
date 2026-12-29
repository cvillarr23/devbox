// Ended sessions from GET /api/history (docs/design/pm-workspace.md): as graph sessions laid beside the
// live ones, and as the /history page's rows. Pure, so node tests cover it.
import {cardPr, cardWorkItem} from './home-model.js';

export const RANGES = ['7d', '30d', 'all'];

/** Every ended session in RESPONSE once, PMs and workers alike. The stubs that name a PM still running,
 * or one the index never saw, are not entries. */
export function entries(response) {
  const out = new Map();
  for (const group of (response && response.epics) || []) {
    for (const {pm, sessions} of group.pms || []) {
      for (const e of [pm, ...(sessions || [])]) if (e && e.archive && !out.has(e.archive)) out.set(e.archive, e);
    }
  }
  return [...out.values()];
}

const epicKey = (e) => String((e && e.epic && e.epic.key) || '').toLowerCase();

/** The PM that took over from ended PM PM: an ended PM that names it as predecessor, else a live session
 * whose own work item is the epic (the PM working it). null when nobody did, so its chain keeps a lane
 * of its own. A live PM that took over by `devbox succeed` on no epic isn't known here: the index sets
 * predecessors on ended PMs only. */
function successor(pm, ended, live) {
  const next = ended.find((e) => e.kind === 'pm' && e.predecessor && e.predecessor === pm.uid);
  if (next) return {uid: next.uid || next.archive, name: next.name};
  const key = epicKey(pm);
  return (key && live.find((s) => s.uid && String(s.key || '').toLowerCase() === key)) || null;
}

/** One ended session as a graph session (graph-model's shape): greyed under its parent by uid, or, for
 * an earlier PM, at the head of the lane of the PM that took over from it. */
function graphSession(e, ended, live) {
  const work = e.work_item || {};
  const next = e.kind === 'pm' ? successor(e, ended, live) : null;
  return {
    name: e.name,
    uid: e.uid || e.archive,
    title: work.title || undefined,
    state: 'ended',
    ended: true,
    kind: e.kind,
    endedAt: e.ended_at,
    startedAt: e.started_at,
    parentUid: next ? next.uid : e.parent_uid || undefined,
    preceded: !!next,
    successor: next ? next.name : undefined,
    key: work.key,
    wi: cardWorkItem(work),
    wiState: work.state,
    links: work.links,
    epic: work.parent || undefined,
    prs: (e.prs || []).map((p) => cardPr({ref: p.ref, lifecycle: p.state})).filter(Boolean),
  };
}

/** LIVE graph sessions with the ended sessions of RESPONSE added, skipping any a live session still holds. */
export function withHistory(live, response) {
  const ended = entries(response);
  const uids = new Set(live.map((s) => s.uid).filter(Boolean));
  return [...live, ...ended.filter((e) => !uids.has(e.uid)).map((e) => graphSession(e, ended, live))];
}

/** How long a session ran: "3h 20m", "2d 4h", "12m". */
export function duration(start, end) {
  if (start == null || end == null || end < start) return '';
  const m = Math.floor((end - start) / 60);
  if (m < 60) return `${m}m`;
  if (m < 1440) return `${Math.floor(m / 60)}h${m % 60 ? ` ${m % 60}m` : ''}`;
  return `${Math.floor(m / 1440)}d${Math.floor((m % 1440) / 60) ? ` ${Math.floor((m % 1440) / 60)}h` : ''}`;
}

/** An entry as a /history row: name, work item, PR pills, how long it ran and when it ended. */
export function row(e) {
  const work = e.work_item || {};
  return {
    key: e.archive,
    name: e.name,
    pm: e.kind === 'pm',
    title: work.title || '',
    wi: cardWorkItem(work),
    closed: String(work.state || '').toUpperCase() === 'CLOSED',
    prs: (e.prs || []).map((p) => cardPr({ref: p.ref, lifecycle: p.state})).filter(Boolean),
    ran: duration(e.started_at, e.ended_at),
    endedAt: e.ended_at,
  };
}

/** A PM group's head: its name, and whether it ended or is still running. */
export function pmHead(pm) {
  if (!pm) return {name: 'No PM', state: ''};
  if (pm.live) return {name: pm.name, state: 'running'};
  return {name: pm.name || 'an ended PM', state: 'ended'};
}

/** Where an epic's graph is: /graph with History on in RANGE, scoped to that epic. */
export function graphUrl(epic, range) {
  const q = new URLSearchParams({history: range});
  if (epic && epic.key) q.set('epic', epic.key);
  return '/graph?' + q;
}
