// Starting sessions from the desktop: the dashboard's New session dialog asks these instead of calling the
// gateway. No DOM, so node tests cover it.
import {errorOf} from './action-model.js';

/** How long a new session may take to appear in the live tree before it is not opened by itself. */
export const PENDING_MS = 30000;

const FIELDS = ['name', 'environment', 'cwd', 'agent', 'provider', 'model', 'effort'];

/** Keeps only the fields the core's request struct reads. */
function requestOf(body) {
  const request = {};
  for (const field of FIELDS) if (body[field] !== undefined) request[field] = body[field];
  return request;
}

const rethrow = (call) =>
  Promise.resolve()
    .then(() => call())
    .catch((problem) => {
      throw errorOf(problem);
    });

/**
 * The dashboard's four reads, each turned into its core command. Any other URL is refused: the page never
 * calls a gateway itself.
 */
function read(core, gateway, url) {
  if (typeof url !== 'string' || !url.startsWith('/')) throw new Error(`The app can’t read ${url}`);
  const parsed = new URL(url, 'http://devbox.local');
  const path = parsed.pathname;
  if (path === '/api/environments' && parsed.search === '') return core.environments(gateway);
  if (path === '/api/providers' && parsed.search === '?keys=0') return core.providers(gateway);
  const match = path.match(/^\/api\/providers\/([^/]+)\/(models|spend)$/);
  if (!match) throw new Error(`The app can’t read ${url}`);
  const provider = decodeURIComponent(match[1]);
  const query = parsed.searchParams;
  if (match[2] === 'models')
    return core.providerModels(gateway, provider, query.get('agent') ?? '', query.get('environment') ?? '');
  return core.providerSpend(gateway, provider, query.get('environment') ?? '');
}

/** The core command a createSession request makes. A child always uses the parent uid the caller gave. */
function create(core, gateway, parent, {path, body}) {
  const request = requestOf(body);
  if (path === '/api/sessions') return core.sessionCreate(gateway, request);
  if (path === '/api/spawn') return core.sessionSpawn(gateway, parent ? parent.uid : null, request);
  throw new Error(`The app can’t create a session at ${path}`);
}

/** The `createSession` and `fetchJson` that `NewSessionModal` needs for GATEWAY, under PARENT (a session). */
export function startCalls(core, gateway, parent) {
  return {
    createSession: (request) => rethrow(() => create(core, gateway, parent, request)),
    fetchJson: (url) => rethrow(() => read(core, gateway, url)),
  };
}

/** The gateway the new-session key opens: the open session's, else the first connected one, else null. */
export function newSessionGateway(overview, openSession) {
  const connected = (overview?.gateways || []).filter((gateway) => gateway.status.kind === 'connected');
  const open = openSession && connected.find((gateway) => gateway.id === openSession.gateway);
  return open ? open.id : (connected[0]?.id ?? null);
}

/** Every `gateway/uid` key of the live tree. */
export function sessionKeys(gateways) {
  const keys = new Set();
  for (const gateway of gateways) for (const node of gateway.nodes || []) keys.add(`${gateway.gateway}/${node.uid}`);
  return keys;
}

/**
 * What to do with a pending start: 'open' once the tree has its uid, 'drop' after 30 s or once the user
 * opened another session, and 'wait' otherwise. A start without a uid (uid null) is dropped: names can be
 * reused, so it is never matched by name.
 */
export function pendingDecision(pending, {keys, openKey, now}) {
  if (!pending || !pending.uid) return 'drop';
  if (openKey && openKey !== pending.openedKey) return 'drop';
  if (now - pending.at >= PENDING_MS) return 'drop';
  return keys.has(`${pending.gateway}/${pending.uid}`) ? 'open' : 'wait';
}
