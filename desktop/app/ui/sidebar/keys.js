// The keys of the sidebar. No DOM of its own, so node tests cover it.

/** Cmd on macOS. Elsewhere Ctrl+Shift, since a program in the terminal may want Ctrl and a letter. */
const chords = {
  next: {letter: 'j', macShift: false},
  new: {letter: 'n', macShift: false},
  sidebar: {letter: 'e', macShift: true},
};

const isHeld = ({macShift}, {metaKey, ctrlKey, shiftKey, altKey}, isMac) => {
  if (altKey) return false;
  if (isMac) return metaKey && !ctrlKey && shiftKey === macShift;
  return ctrlKey && shiftKey && !metaKey;
};

/**
 * 'next' opens the next session that needs the user, 'new' starts a session, 'sidebar' goes to the sidebar;
 * null is not ours.
 */
export function shortcutOf(event, isMac) {
  const letter = event.key.toLowerCase();
  const found = Object.entries(chords).find(([, chord]) => chord.letter === letter && isHeld(chord, event, isMac));
  return found ? found[0] : null;
}

const STEPS = {ArrowUp: -1, ArrowDown: 1};

/** The row an arrow goes to from row AT of COUNT, or null. The ends don't wrap. */
export function rowAfter(key, at, count) {
  const to = at + STEPS[key];
  return to >= 0 && to < count ? to : null;
}

/** Whether KEY folds or unfolds a row that is OPEN. */
export const folds = (key, open) => (key === 'ArrowLeft' && open) || (key === 'ArrowRight' && !open);
