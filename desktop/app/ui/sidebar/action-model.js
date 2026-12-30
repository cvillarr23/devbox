// The dashboard's session menu and dialog, pointed at the Rust core. No DOM, so node tests cover it.
import {attentionOf, menuItems} from '/static/ui/session/attention-model.js';
import {handUpTarget, restartSession} from '/static/ui/session/session-actions.js';
import {problemText} from '../gateways/gateways-model.js';

/** What the menu leaves out: the app has no page or settings for these yet. */
export const HIDDEN = ['open', 'terminal', 'handoff', 'succeed', 'workflow', 'copy'];

/** The dashboard's components read an error's message, and tell a change made meanwhile by status 409. */
export function errorOf(problem) {
  const error = new Error(problemText(problem));
  return problem?.kind === 'stale' ? Object.assign(error, {status: 409}) : error;
}

const rethrow = (call) =>
  call.catch((problem) => {
    throw errorOf(problem);
  });

/** The app opens no links yet, so a PR keeps no address. */
const withoutLinks = (session) => ({
  ...session,
  pr_list: (session.pr_list || []).map((pr) => ({...pr, url: undefined})),
});

/** `gatewayCalls` of app/web for the sessions of GATEWAY, over CORE. */
export function callsFor(core, gateway) {
  const at = ({uid}) => ({gateway, uid});
  return {
    attention: (session, request) => rethrow(core.attention(at(session), request)),
    message: (session, message) => rethrow(core.message(at(session), message)),
    // The menu only ever forces it.
    reconnect: (session) => rethrow(core.reconnect(at(session))),
    kill: (session) => rethrow(core.end(at(session))),
    openNeeds: (session) => rethrow(core.needs(at(session))),
    listSessions: async () => (await rethrow(core.sessions(gateway))).map(withoutLinks),
  };
}

/** Whether "Mark as seen" has something to do. */
export const isUnseen = (node) => !!node.attention && !node.attention.seen_at && attentionOf(node).level !== 'idle';

export const markSeen = (node) => ({action: 'seen', base_rev: node.attention.rev});

/** The attention entries the row menu offers for NODE, with PM for Tell PM. */
export function rowMenuIds(node, pm) {
  if (!node?.attention) return [];
  return menuItems(node.attention, {pm, shell: node.kind === 'shell'}).map((item) => item.id);
}

/** The live parent of NODE on GATEWAY, as the row menu finds it, or null. */
export function livePm(node, gateway) {
  const nodes = gateway?.nodes || [];
  const name = handUpTarget(node, nodes);
  if (!name) return null;
  return nodes.find((each) => each.name === name) || {name};
}

/** Restart through the dashboard's in-flight guard, so overlapping restarts cannot kill each other's terminal. */
export const restartSessionFor = (core, gateway, node) => restartSession(node, callsFor(core, gateway));

/** The line the dialog adds: which gateway, and what happens to the children. */
export function endNote(node, {label, nodes}) {
  const children = nodes.filter((other) => (node.children || []).includes(other.name) && other.kind !== 'shell');
  const where = `It is on the gateway ${label}.`;
  if (!children.length) return where;
  const many = children.length === 1 ? 'Its 1 child session keeps' : `Its ${children.length} child sessions keep`;
  return `${where} ${many} running.`;
}
