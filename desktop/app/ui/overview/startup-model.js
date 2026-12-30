// What the window shows first: the Overview, the last session, or a wait until the gateway list is known.
// Pure, so node tests cover it.

/**
 * {openOn, last, gateways} -> 'wait' | 'overview' | 'session'. OPENON is null before the settings load,
 * and GATEWAYS is null before the first session snapshot. A saved session opens while its gateway still
 * lists its uid, even offline; a complete or stale list without it means it ended.
 */
export function startupChoice({openOn, last, gateways}) {
  if (openOn == null) return 'wait';
  if (openOn !== 'last-session') return 'overview';
  if (!last) return 'overview';
  if (!gateways) return 'wait';
  const own = gateways.find((gateway) => gateway.gateway === last.gateway);
  if (!own) return 'overview';
  if ((own.nodes || []).some((node) => node.uid === last.uid)) return 'session';
  return own.complete || own.stale ? 'overview' : 'wait';
}
