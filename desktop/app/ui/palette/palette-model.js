// Pure search and ordering for the command palette and session switcher.
import {attentionOf} from '/static/ui/session/attention-model.js';

const SEPARATOR = /[\s\-_./:]/;

/** Split a query into the words the user typed. */
export function queryTerms(query) {
  return String(query || '')
    .toLowerCase()
    .trim()
    .split(/\s+/)
    .filter(Boolean);
}

/**
 * How well QUERY's characters appear in TEXT, or null when they do not. Exact text and prefixes beat
 * word boundaries and runs of adjacent characters; later and more scattered matches lose points.
 */
export function fuzzyScore(query, text) {
  const needle = String(query || '').toLowerCase();
  const haystack = String(text || '').toLowerCase();
  if (!needle) return 0;
  if (!haystack) return null;
  if (haystack === needle) return 1000;
  if (haystack.startsWith(needle)) return 800 + needle.length / haystack.length - haystack.length * 0.001;

  let score = 0;
  let from = 0;
  let previous = -1;
  let first = -1;
  for (const ch of needle) {
    const at = haystack.indexOf(ch, from);
    if (at === -1) return null;
    if (first === -1) first = at;
    if (at === previous + 1) score += 8;
    else score -= Math.min(4, Math.max(0, at - previous - 1)) + 1;
    if (at === 0 || SEPARATOR.test(haystack[at - 1] || '')) score += 12;
    score += 1;
    previous = at;
    from = at + 1;
  }
  return score - first * 0.01;
}

/** Sum the best score for each query word across FIELDS; null if any word is missing. */
function scoreFields(terms, fields) {
  if (!terms.length) return 0;
  let total = 0;
  for (const term of terms) {
    let best = null;
    for (const field of fields) {
      const score = fuzzyScore(term, field);
      if (score !== null && (best === null || score > best)) best = score;
    }
    if (best === null) return null;
    total += best;
  }
  return total;
}

const commandScore = (command, terms) => scoreFields(terms, [command.title, command.id, ...(command.keywords || [])]);

/** Commands matching QUERY, best first, with table order breaking ties. */
export function rankCommands(commands, query) {
  const terms = queryTerms(query);
  return commands
    .map((command, index) => ({command, index, score: commandScore(command, terms)}))
    .filter((item) => item.score !== null)
    .sort((a, b) => b.score - a.score || a.index - b.index)
    .map(({command}) => command);
}

/** The live session nodes from every gateway, carrying the gateway's label and stale flag. */
export function sessionsOf(gateways) {
  return (gateways || []).flatMap((gateway) =>
    (gateway.nodes || []).map((node) => ({
      ...node,
      gateway: gateway.gateway,
      gatewayLabel: gateway.label,
      stale: !!gateway.stale,
    })),
  );
}

const waitingRank = (session) => (attentionOf(session).level === 'needs' ? 0 : 1);
const recent = (session) => Number(session.last_activity_at) || 0;
const sessionFields = (session) => [session.title, session.name, session.gatewayLabel];

/** Sessions that need the user first, then the most recent activity. A typed query scores first. */
export function rankSessions(sessions, query) {
  const terms = queryTerms(query);
  const items = (sessions || []).map((session, index) => ({
    session,
    index,
    score: scoreFields(terms, sessionFields(session)),
  }));
  const matching = items.filter((item) => item.score !== null);
  const byActivity = (a, b) =>
    waitingRank(a.session) - waitingRank(b.session) || recent(b.session) - recent(a.session) || a.index - b.index;
  const sorted = terms.length
    ? matching.sort(
        (a, b) =>
          b.score - a.score ||
          waitingRank(a.session) - waitingRank(b.session) ||
          recent(b.session) - recent(a.session) ||
          a.index - b.index,
      )
    : matching.sort(byActivity);
  return sorted.map(({session}) => session);
}

/**
 * One list for the command palette: commands and sessions scored together. Empty input lists commands
 * in table order, then SESSIONS in switcher order.
 */
export function rankPalette(query, commands, sessions) {
  const terms = queryTerms(query);
  if (!terms.length) {
    return [
      ...commands.map((command, index) => ({kind: 'command', command, score: 0, index})),
      ...(sessions || []).map((session, index) => ({kind: 'session', session, score: 0, index})),
    ].map(({kind, command, session}) => ({kind, ...(command ? {command} : {session})}));
  }
  const items = [
    ...commands.map((command, index) => ({
      kind: 'command',
      command,
      score: commandScore(command, terms),
      index,
    })),
    ...(sessions || []).map((session, index) => ({
      kind: 'session',
      session,
      score: scoreFields(terms, sessionFields(session)),
      index,
    })),
  ];
  return items
    .filter((item) => item.score !== null)
    .sort((a, b) => b.score - a.score || (a.kind === b.kind ? 0 : a.kind === 'command' ? -1 : 1) || a.index - b.index)
    .map(({kind, command, session}) => ({kind, ...(command ? {command} : {session})}));
}
