// What the window knows and says about the gateways' browsers. No DOM, so node tests cover it.
import {problemText} from '../gateways/gateways-model.js';

const NOTES = {
  connecting: () => ({text: 'Connecting…'}),
  starting: () => ({text: 'Starting the browser…'}),
  stopping: () => ({text: 'Stopping the browser…'}),
  stopped: ({failed}, label) => ({
    text: failed ? `The browser did not start. ${failed}` : `The browser of ${label} isn’t running.`,
    action: 'start',
  }),
  unavailable: (state, label) => ({text: `${label} has no browser.`}),
  lost: ({problem}) => ({text: `The browser’s screen is gone. ${problemText(problem)}`, action: 'reconnect'}),
};

/** {text, action?} over the pane while its screen isn't live, or null. */
export const noteOf = (state, label) => NOTES[state.kind]?.(state, label) ?? null;

/** Whether a page that an agent opens is a reason to connect again. */
export const isDown = ({kind}) => kind === 'stopped' || kind === 'lost';

/** The session of GATEWAY that last opened a page, or null. */
function newestOpen({gateway, nodes}) {
  const opens = nodes.filter((node) => node.last_remote_open);
  if (!opens.length) return null;
  const node = opens.reduce((a, b) => (b.last_remote_open > a.last_remote_open ? b : a));
  return {gateway, name: node.title || node.name, at: node.last_remote_open};
}

/**
 * The pages that agents opened since the last call, the newest of each gateway. SEEN is what the last call
 * gave, or null. A gateway's first whole list only says from when to count.
 */
export function followOpens(seen, gateways) {
  const next = new Map(seen);
  const fresh = [];
  for (const gateway of gateways.filter((each) => each.complete)) {
    const newest = newestOpen(gateway);
    const before = next.get(gateway.gateway);
    if (before !== undefined && newest && newest.at > before) fresh.push(newest);
    next.set(gateway.gateway, Math.max(before ?? 0, newest?.at ?? 0));
  }
  return {seen: next, fresh};
}

/** The id of the gateway whose browser CURRENT, the session in use, would want; null when none has one. */
export function browserGateway(gateways, current) {
  const able = gateways.filter((gateway) => gateway.browser);
  const own = able.find((gateway) => gateway.gateway === current?.gateway);
  return (own ?? able[0])?.gateway ?? null;
}

/** What a Browser pane shows of the gateway with the id. One that was removed has no name left. */
export function gatewayNow(gateways, id) {
  const own = gateways.find((gateway) => gateway.gateway === id);
  return {id, label: own?.label ?? 'This gateway', stale: own?.stale ?? false};
}
