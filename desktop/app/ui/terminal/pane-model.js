// What a pane says about its terminal. The core sends the kinds (desktop/app/src/terminal/step.rs).
import {problemText} from '../gateways/gateways-model.js';
import {keyOf} from '../sidebar/sidebar-model.js';

const OVERLAYS = {
  connecting: () => ({text: 'Connecting…'}),
  open: () => ({text: 'Connecting…'}),
  retrying: () => ({text: 'Reconnecting…'}),
  'gateway-away': (gateway) => ({text: `Waiting for ${gateway}…`}),
  starting: () => ({text: 'The session is starting…'}),
  disconnected: () => ({text: 'Session disconnected', canReconnect: true}),
  'let-go': () => ({text: 'Connecting…'}),
  'left-out': () => ({text: 'Closed, because too many terminals are open.'}),
  ended: () => ({text: 'This session has ended or was replaced.'}),
  removed: (gateway) => ({text: `${gateway} was removed from the app.`}),
  failed: (_, problem) => ({text: `The terminal can’t be opened. ${problemText(problem)}`}),
};

/**
 * {text, canReconnect?} over the terminal, or null while it is live. `open` is not live yet: the screen from
 * before stays until the new one arrives.
 */
export function overlayOf({kind, live, problem}, gatewayLabel) {
  return live ? null : OVERLAYS[kind](gatewayLabel, problem);
}

const FINAL = ['ended', 'removed', 'failed'];

/**
 * Whether a pane has nothing left to show. One that ended stays while it is the current one, even when
 * Settings hides it, so the user can read why; one that was left out goes at once.
 */
export function isOver({kind}, isCurrent) {
  return kind === 'left-out' || (!isCurrent && FINAL.includes(kind));
}

/** TERMINALS after KEY is taken away: its session leaves, and none is current if it was the current one. */
export function withoutTerminal({sessions, current}, key) {
  return {
    current: current && keyOf(current) === key ? null : current,
    sessions: sessions.filter((session) => keyOf(session) !== key),
  };
}

const MARK = /^\x1b\]7075;[^\x07]*\x07$/;

/** Whether BYTES only tell the terminal's mode. The gateway sends that first, before anything to see. */
export function isOnlyMark(bytes) {
  return bytes.length < 64 && MARK.test(String.fromCharCode(...bytes));
}

/** The grid that fits into BOX, or null when nothing is laid out: a hidden pane must never send its size. */
export function fitGrid(box, cell) {
  if (!(box.width > 0 && box.height > 0 && cell.width > 0 && cell.height > 0)) return null;
  return {
    columns: Math.max(2, Math.floor(box.width / cell.width)),
    rows: Math.max(1, Math.floor(box.height / cell.height)),
  };
}
