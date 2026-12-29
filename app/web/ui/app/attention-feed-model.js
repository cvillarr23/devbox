// The attention feed's pure part: the gateway-wide stream (GET /api/events) folded into the needs-you
// count, the title and favicon that carry it, and the browser notification for an `attention` event (one
// per entry into needs). No DOM and relative imports only, so the shared worker can load it too.

// A snapshot replaces every node; a patch replaces whole nodes, and null removes one. An older patch is ignored.
export function reduce(state, kind, data) {
  if (kind === 'snapshot') return {rev: data.rev, nodes: {...(data.nodes || {})}};
  if (kind !== 'patch' || !state || data.rev < state.rev) return state;
  const nodes = {...state.nodes};
  for (const [name, node] of Object.entries(data.nodes || {})) {
    if (node === null) delete nodes[name];
    else nodes[name] = node;
  }
  return {rev: data.rev, nodes};
}

// Sessions at needs, at every depth.
export const count = (state) =>
  state ? Object.values(state.nodes).filter((n) => n && n.attention && n.attention.level === 'needs').length : 0;

// The same count from a GET /api/sessions list, for when the stream is unavailable.
export const countList = (list) =>
  Array.isArray(list) ? list.filter((s) => s && s.attention && s.attention.level === 'needs').length : 0;

// "(3) devbox" while 3 sessions need you; BASE alone at 0. A count already on BASE is replaced.
export const titleWith = (base, n) => {
  const bare = String(base || '').replace(/^\(\d+\) /, '');
  return n > 0 ? `(${n}) ${bare}` : bare;
};

const REASON_TEXT = {
  prompt: 'is waiting for input',
  question: 'asked a question',
  plan: 'has a plan to approve',
  stuck: 'is stuck',
  ci_red: 'has failing checks',
  pr_ready: 'has a PR ready for review',
  blocked: 'is blocked',
  needs_item: 'needs you',
  step: 'has comments to read',
};

// The notification for an attention event: {title, body, tag, url}. One tag per session, so several open
// tabs that each show it collapse into one, and a newer entry replaces an older one.
export function notification(event) {
  const ref = event.ref && /#\d+$/.test(event.ref) ? ' · ' + event.ref : '';
  return {
    title: `${event.session} ${REASON_TEXT[event.reason] || 'needs you'}`,
    body: (event.pm ? `Under ${event.pm}` : 'devbox') + ref,
    tag: 'devbox-attention-' + event.session,
    url: '/view/' + encodeURIComponent(event.session),
  };
}

// A plain favicon for pages without their own: the devbox mark, with an amber dot while sessions need you.
export function faviconSvg(n) {
  const dot = n > 0 ? '<circle cx="25" cy="7" r="6.5" fill="#f59e0b" stroke="#111" stroke-width="2"/>' : '';
  return (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect x="2" y="4" width="26" height="26" rx="6" fill="#1b1e22"/>' +
    '<path d="M9 13l5 4-5 4M16 23h7" fill="none" stroke="#e7e9ec" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>' +
    dot +
    '</svg>'
  );
}
