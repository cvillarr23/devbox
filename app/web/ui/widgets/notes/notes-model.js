// Notes: the pure parts of the widget, so the merge and fold rules have node tests. The widget
// (widgets/10-notes.js) owns the requests; the markdown parser and setTask live in ui/base/markdown-model.js.

// The folded level-2 titles in a stored pref, or none when it is missing or malformed.
export const foldedTitles = (stored) => (Array.isArray(stored) ? stored.filter((t) => typeof t === 'string') : []);

// TITLES with TITLE folded (open false) or unfolded.
export function setFold(titles, title, open) {
  const rest = titles.filter((t) => t !== title);
  return open ? rest : rest.concat(title);
}

// A ticked box is a one-line change, so when the file moved under it, tick the same task in the
// newer content instead of asking. Returns the merged text, or null when the task is gone or the
// change was not just a tick.
export function mergeTick(setTask, remoteContent, pending) {
  if (!pending) return null;
  return setTask(remoteContent, pending.line, pending.label, pending.checked);
}
