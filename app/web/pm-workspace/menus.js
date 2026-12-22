import {M, ws, isPhone, hideKey} from './state.js';
import * as SA from '../ui/session-actions.js';
import {el} from './dom.js';
import {render, showMessages} from './index.js';
import {setMaximized, syncFrames} from './frames.js';

// The ⋯ menu of a child or shell, drawn by the shared session-actions component into a host element that
// lives as long as the page: the rail and header re-render often, and an open menu must survive that.
const menuHosts = new Map();

// Moving a menu host into a rebuilt container drops focus from an open menu's item; put it back.
export function keepFocus(rebuild) {
  const at = document.activeElement;
  const inMenu = at && at.closest && at.closest('.ws-menu-host');
  rebuild();
  if (inMenu && at.isConnected) at.focus();
}

// A child that has gone takes its menu, and any open Kill dialog, with it.
export function pruneMenus() {
  const live = new Set([...Object.keys(ws.state.nodes || {}), ...M.shells(ws.state).map((sh) => sh.name)]);
  for (const [key, host] of menuHosts) {
    if (live.has(key.slice(key.indexOf(':') + 1))) continue;
    SA.unmount(host);
    menuHosts.delete(key);
  }
}

export function sessionMenu(n, where) {
  const key = where + ':' + n.name;
  if (!menuHosts.has(key)) menuHosts.set(key, el('span', undefined, 'ws-menu-host'));
  const host = menuHosts.get(key);
  const inHeader = where === 'header';
  const hidden = !!ws.ctx.prefs.get(hideKey(), false);
  const extra = inHeader ? [
    !isPhone() && {id: 'maximize', icon: 'split', label: 'Maximize', run: () => setMaximized(true)},
    {id: 'hide-terminal', icon: 'terminal', label: hidden ? 'Show terminal' : 'Hide terminal', run: () => { ws.ctx.prefs.set(hideKey(), !hidden); ws.lastText = {}; render(); syncFrames(); }},
    {id: 'message', icon: 'message', label: 'Message', run: () => showMessages(n.name)},
    window.devboxMembership && n.kind !== 'shell' && {id: 'detach', icon: 'handoff', label: 'Detach', run: () => devboxMembership.detach(n.name, ws.ctx.pm)}].filter(Boolean) : [];
  SA.mount(host, {session: n, extra, urls: {terminal: M.terminalHref(n.name, ws.ctx.pm, isPhone())}, beforeInput: (s) => ws.leases.event(s.name, 'blur'),
    onError: (message) => alert(message)});
  return host;
}
