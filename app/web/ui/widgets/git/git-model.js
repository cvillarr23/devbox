// The Git widget's words for a /git answer (devbox.agents.git_status). Pure.

export const branchName = (s) => s.branch || (s.head || '').slice(0, 7);

export function tracking(s) {
  if (s.detached) return 'Detached HEAD';
  if (!s.upstream) return 'No upstream';
  if (s.ahead === null) return `Upstream ${s.upstream} is gone`;
  const apart = [s.ahead && `${s.ahead} ahead`, s.behind && `${s.behind} behind`].filter(Boolean).join(', ');
  return apart ? `${apart} ${s.upstream}` : `Up to date with ${s.upstream}`;
}

// The badges: what is uncommitted (or that nothing is), then the stashes.
export function counts(s) {
  const dirty = [
    s.conflicts && {text: `${s.conflicts} conflicted`, tone: 'bad'},
    s.changed && {text: `${s.changed} changed`},
    s.untracked && {text: `${s.untracked} untracked`},
  ].filter(Boolean);
  const stashes = s.stashes ? [{text: `${s.stashes} ${s.stashes === 1 ? 'stash' : 'stashes'}`}] : [];
  return [...(dirty.length ? dirty : [{text: 'Clean', tone: 'done'}]), ...stashes];
}

export function badgeText(s) {
  const files = s.state === 'ok' ? s.changed + s.untracked : 0;
  return files ? `${files} uncommitted` : null;
}

export const gitError = (r) => 'Could not read git status: ' + ((r.data && r.data.error) || r.status);
