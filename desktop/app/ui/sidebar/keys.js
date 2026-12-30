// The keys of the sidebar. No DOM of its own, so node tests cover it.

const STEPS = {ArrowUp: -1, ArrowDown: 1};

/** The row an arrow goes to from row AT of COUNT, or null. The ends don't wrap. */
export function rowAfter(key, at, count) {
  const to = at + STEPS[key];
  return to >= 0 && to < count ? to : null;
}

/** Whether KEY folds or unfolds a row that is OPEN. */
export const folds = (key, open) => (key === 'ArrowLeft' && open) || (key === 'ArrowRight' && !open);
