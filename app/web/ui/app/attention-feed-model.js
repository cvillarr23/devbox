// The attention feed's pure part: the gateway-wide stream (GET /api/events) folded into the needs-you
// count, the title and favicon that carry it, and the browser notification for an `attention` event (one
// per entry into needs). No DOM and relative imports only, so the shared worker can load it too.

import {mascotArt} from './mascot.js';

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

const amberDot = (x, y, r) => `<circle cx="${x}" cy="${y}" r="${r}" fill="#f59e0b" stroke="#111" stroke-width="2"/>`;

const icon = (art, badges) =>
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">' +
  `<g transform="scale(2)" shape-rendering="crispEdges">${art}</g>${badges}</svg>`;

// A plain favicon for pages without their own: the devbox mark, with an amber dot while sessions need you.
export const faviconSvg = (n) => icon(mascotArt(), n > 0 ? amberDot(27, 5, 4) : '');

// The bottom-right badge of a session's state; drawn small enough to leave the cursor in view.
function stateBadge(state) {
  const glyphs = {
    waiting: [
      '#f59e0b',
      '<rect x="21.6" y="17" width="2.8" height="7.5" rx="1.2" fill="#111"/><circle cx="23" cy="27.6" r="1.6" fill="#111"/>',
    ],
    done: [
      '#22c55e',
      '<path d="M18.5 23.2l3 3 5.5-6" fill="none" stroke="#111" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>',
    ],
  };
  if (!glyphs[state]) return '';
  const [fill, glyph] = glyphs[state];
  return (
    '<g transform="translate(6.75 6.75) scale(.75)">' +
    `<circle cx="23" cy="23" r="9" fill="${fill}" stroke="#111" stroke-width="2"/>${glyph}</g>`
  );
}

// A session page's favicon: the mark posed for STATE, in the session's colour. NEEDS (sessions that need
// you, anywhere) adds an amber dot at the top left, unless this session's own badge already says waiting.
export function sessionIconSvg({color, state, frame, needs}) {
  const elsewhere = needs > 0 && state !== 'waiting' ? amberDot(4.5, 4.5, 3.5) : '';
  return icon(mascotArt({hoodie: color, pose: state, frame}), stateBadge(state) + elsewhere);
}
