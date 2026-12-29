// The Work widget's pure parts: what the form holds and the `session-set` body it saves.
// A form edits a title, a work item and PR changes (refs added, refs removed) against the meta it
// was opened on, and saves only those changes, so a PR an agent recorded meanwhile is kept.

export const PR_REF = /^[\w.-]+\/[\w.-]+#\d+$/;

const same = (a, b) => a.toLowerCase() === b.toLowerCase();

// The work item as the user types it: a stored item's key, or ''.
export const workItemText = (meta) => (meta.work_item && meta.work_item.key) || '';

// The form opened on META. It keeps the title and work item it started from (was*), so a save
// sends a field only when the user changed it, not when a poll brought in a newer stored value.
export const emptyForm = (meta) => {
  const title = meta.title || '';
  const issue = workItemText(meta);
  return {title, issue, wasTitle: title, wasIssue: issue, added: [], removed: []};
};

// The PRs the form shows: the stored ones minus those removed, then those added.
export function shownPrs(meta, form) {
  const kept = (meta.prs || []).filter((ref) => !form.removed.some((r) => same(r, ref)));
  return [...kept, ...form.added.filter((ref) => !kept.some((r) => same(r, ref)))];
}

// The form after adding TEXT as a PR. error is set when TEXT is not owner/repo#N.
export function withPr(meta, form, text) {
  const ref = text.trim();
  if (!PR_REF.test(ref)) return {form, error: 'Use owner/repo#N, such as acme/web#12'};
  if (shownPrs(meta, form).some((r) => same(r, ref))) return {form, error: ref + ' is already listed'};
  const removed = form.removed.filter((r) => !same(r, ref));
  const stored = (meta.prs || []).some((r) => same(r, ref));
  return {form: {...form, removed, added: stored ? form.added : [...form.added, ref]}};
}

export function withoutPr(meta, form, ref) {
  const stored = (meta.prs || []).some((r) => same(r, ref));
  return {
    ...form,
    added: form.added.filter((r) => !same(r, ref)),
    removed: stored ? [...form.removed, ref] : form.removed,
  };
}

// The request body for the changes in FORM; META only decides which PR changes still apply, or null when there are none.
export function workBody(meta, form) {
  const body = {};
  if (form.title.trim() !== form.wasTitle.trim()) body.title = form.title.trim();
  if (form.issue.trim() !== form.wasIssue.trim()) body.issue = form.issue.trim();
  const added = form.added.filter((ref) => !(meta.prs || []).some((r) => same(r, ref)));
  const removed = form.removed.filter((ref) => (meta.prs || []).some((r) => same(r, ref)));
  if (added.length) body.add_pr = added;
  if (removed.length) body.remove_pr = removed;
  return Object.keys(body).length ? body : null;
}
