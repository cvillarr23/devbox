// The toasts for the links that agents open. No DOM, so node tests cover it.
import {sessionsIn} from '../layout/view-model.js';

/** Older toasts make room: a list that covers the terminals helps nobody. */
export const MOST_TOASTS = 4;
/** How long a toast stays that needs nothing from the user. */
export const TOAST_MS = 12_000;

export const ELSEWHERE = 'It was opened in another place, or is being opened there. Try again in half a minute.';

export const shownSessions = (layout) => sessionsIn(layout).map(({gateway, uid}) => ({gateway, uid}));

export const toastKey = ({gateway, id}) => `${gateway}/${id}`;

/** TOASTS with NOTE, what the core says about one link, in the place of an older one about the same link. */
export function withNote(toasts, note) {
  const key = toastKey(note);
  const others = toasts.filter((toast) => toast.key !== key);
  return [...others, {key, note, busy: false, copied: false, problem: ''}].slice(-MOST_TOASTS);
}

export const withChange = (toasts, key, change) =>
  toasts.map((toast) => (toast.key === key ? {...toast, ...change} : toast));

export const without = (toasts, key) => toasts.filter((toast) => toast.key !== key);

const HEADINGS = {opened: 'Opened', failed: 'Not opened', refused: 'Not opened'};

export const headingOf = ({outcome}) => HEADINGS[outcome.kind];

/** Why a link didn't open, or ''. */
export function reasonOf({outcome}) {
  if (outcome.kind === 'refused') return 'The app opens only http and https addresses without a name or password.';
  return outcome.kind === 'failed' ? outcome.reason : '';
}

export const canOpen = ({outcome}) => outcome.kind === 'failed';

/** Whether the toast goes away by itself. */
export const isBrief = ({note, problem}) => note.outcome.kind === 'opened' && !problem;
