// PR badges for the workspace rail and child header, from node.pr (the PR watcher's summary).
// describe() is pure; the badge is registered with the workspace when it is loaded in a page.
(function (root) {
  const LABELS = {
    draft: ['draft', 'muted'], ready: ['in review', 'info'], checks_failed: ['checks failed', 'bad'],
    changes_requested: ['changes requested', 'bad'], approved: ['approved', 'good'],
    merge_ready: ['ready to merge', 'good'], merged: ['merged', 'done'], closed: ['closed', 'muted'],
  };
  const safeUrl = (u) => (typeof u === 'string' && /^https?:\/\//i.test(u) ? u : '');

  function describe(pr) {
    if (!pr || typeof pr !== 'object') return null;
    const entry = LABELS[pr.lifecycle];
    if (!entry) return null;
    const num = /#(\d+)$/.exec(String(pr.ref || ''));
    const failed = Array.isArray(pr.failed) ? pr.failed.map(String) : [];
    let text = entry[0];
    if (pr.lifecycle === 'checks_failed' && failed.length) text += ' (' + failed.length + ')';
    const title = [String(pr.ref || ''), entry[0]].concat(failed.length ? ['failing: ' + failed.join(', ')] : []).join(' · ');
    return {text: (num ? '#' + num[1] + ' ' : '') + text, tone: entry[1], title, url: safeUrl(pr.url)};
  }

  function badge(pr) {
    const d = describe(pr);
    if (!d) return null;
    const e = document.createElement(d.url ? 'a' : 'span');
    if (d.url) { e.href = d.url; e.target = '_blank'; e.rel = 'noopener'; }
    e.className = 'ws-pr-badge';
    e.dataset.tone = d.tone;
    e.title = d.title;
    e.textContent = d.text;
    return e;
  }

  const api = {describe, badge};
  if (typeof module !== 'undefined') module.exports = api;
  root.devboxPrBadge = api;
  if (root.devboxWorkspace && root.devboxWorkspace.registerPrBadge) root.devboxWorkspace.registerPrBadge((pr) => badge(pr));
})(typeof window !== 'undefined' ? window : globalThis);
