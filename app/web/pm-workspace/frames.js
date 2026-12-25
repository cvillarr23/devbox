import {M, ws, isPhone} from './state.js';
import {html, render as renderUi, Button} from 'devbox/ui';
import {render} from './index.js';
import {releaseShell} from './child.js';
import {leaseEvent, watchTyping} from './typing.js';
import {switchTimer, rememberEnv} from '../ui/app/perf-telemetry.js';
import {releaseWhenHidden} from '../ui/terminal/hidden-release.js';
import {devboxTelemetry} from '../ui/app/telemetry.js';

let maximized = false, maxBar;  // the child terminal fills the window; per page, never saved
const frames = new Map();  // child -> {iframe, loaded}: its terminal, loaded once (see syncFrames)
let frameOrder = [], warming = null, hidden = null;

// The frame host, laid over the pane's slot, and the maximize bar; both live beside the pane.
export function initFrames() {
  ws.frameHost = document.createElement('div');
  ws.frameHost.className = 'ws-frame-host';
  ws.frameHost.style.visibility = 'hidden';
  ws.pane.parentElement.append(ws.frameHost);
  maxBar = document.createElement('div');
  maxBar.className = 'ws-max-bar';
  maxBar.hidden = true;
  ws.pane.parentElement.append(maxBar);
  document.addEventListener('keydown', onMaxKey);
  const ro = new ResizeObserver(() => { sizeSlot(); placeHost(); });
  ro.observe(ws.frameSlot);
  ro.observe(ws.pane);
  ro.observe(ws.pane.parentElement);
  ro.observe(ws.header);  // a taller header (wrapped title, badges) grows the reserve
  ro.observe(ws.frameNote);
  ws.pane.addEventListener('scroll', () => placeHost(), {passive: true});
  addEventListener('resize', () => { syncMax(); sizeSlot(); placeHost(); });
  hidden = releaseWhenHidden({graceMs: isPhone() || matchMedia('(pointer: coarse)').matches ? 0 : 30000, release: releaseFrames,
    restore: () => { render(); syncFrames(); }});
}

// The page is hidden: every frame goes, the shell's too, so a background tab holds no zellij client
// (see hidden-release.js).
function releaseFrames() {
  for (const n of [...frames.keys()]) dropFrame(n);
  releaseShell();
}

// --- child terminals ---------------------------------------------------
// Each child has one writable terminal frame (/s/N/), loaded once and kept connected: the PM's
// children are loaded ahead (up to M.FRAME_CAP), any other viewed child joins the cache, and
// the least recently viewed is dropped past the cap. A switch or a click-in never reloads.
// Only the selected, shown frame is live: a click goes straight into it. Every other frame is
// `inert` (no focus, keys or pointer). A switch never focuses the terminal by itself, so a stray
// key meant for the page can't answer a prompt.
//
// A phone keeps only the frame it shows and loads none ahead (M.framePhoneDrops), and a hidden page
// keeps none (releaseFrames).
//
// Frames sit in frameHost, laid over frameSlot and never hidden with display:none: moving an
// iframe reloads it, and a terminal that loads or resizes with no layout box would send zellij
// a small size and shrink the child for its other viewers. While the slot is not shown the
// host keeps its last size, invisible.
function slotShown() {
  return ws.mode === 'child' && (maxShown() || !!ws.frameSlot.getClientRects().length) && !(ws.ctx.panel && !ws.ctx.panel.hidden);
}

// --- maximize: the host is laid over the whole area below the top bar instead of over the slot.
// The pane, the rail and the PM's terminal keep their layout boxes (the pane is only made
// invisible), so nothing resizes but the frame and a restore returns the exact layout.
const maxWanted = () => M.maxActive(maximized, ws.mode, ws.state && ws.state.nodes[ws.selected], isPhone());
const maxShown = () => maxWanted() && !(ws.ctx.panel && !ws.ctx.panel.hidden);

export function setMaximized(on) {
  if (on && !maximized) devboxTelemetry.feature('pm_maximize');
  maximized = on;
  render();
  syncFrames();
}

function syncMax() {
  if (ws.mode !== 'child') maximized = false;
  const on = maxShown();
  document.body.classList.toggle('ws-max', on);
  maxBar.hidden = !on;
  if (on) renderMaxBar();
}

function renderMaxBar() {
  renderUi(html`<${Button} size="sm" onClick=${() => setMaximized(false)}>Restore ⤡<//>`, maxBar);
}

// Esc restores unless it is on its way to the agent: key events in the terminal frame never reach
// this document, and a dialog or a text field that is open gets its own Esc.
function onMaxKey(e) {
  if (e.key !== 'Escape' || e.defaultPrevented || !maxShown()) return;
  const a = document.activeElement;
  if (a && (a.tagName === 'IFRAME' || a.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName))) return;
  if (document.querySelector('.ws-dialog')) return;
  setMaximized(false);
}

let slotSized = null;  // {height, reserve} of the pane the slot was last sized for

function sizeSlot() {
  const h = ws.pane.clientHeight;
  if (!h) return;
  if (ws.frameSlot.getClientRects().length) {
    const above = ws.frameSlot.getBoundingClientRect().top - ws.pane.getBoundingClientRect().top + ws.pane.scrollTop;
    const scrolling = [ws.linksBox, ws.cards, ws.queue, ws.msgBox].reduce((sum, box) => sum + (box && box.getClientRects().length ? box.getBoundingClientRect().height : 0), 0);
    slotSized = M.slotReserve(h, above, scrolling, parseFloat(getComputedStyle(ws.pane).paddingBottom) || 0, slotSized);
  }
  ws.frameSlot.style.setProperty('--ws-slot-h', M.frameSlotHeight(h, slotSized ? slotSized.reserve : undefined) + 'px');
}

const px = (b) => Object.fromEntries(Object.entries(b).map(([k, v]) => [k, v + 'px']));

function placeHost() {
  if (!ws.frameHost) return;
  if (!slotShown()) {
    ws.frameHost.style.visibility = 'hidden';
    return;
  }
  const box = ws.frameHost.parentElement.getBoundingClientRect();
  if (maxShown()) {
    Object.assign(ws.frameHost.style, {...px(M.maxHostBox(box)), visibility: 'visible', clipPath: 'none'});
    return;
  }
  const r = ws.frameSlot.getBoundingClientRect(), p = ws.pane.getBoundingClientRect();
  Object.assign(ws.frameHost.style, {left: (r.left - box.left) + 'px', top: (r.top - box.top) + 'px', width: r.width + 'px', height: r.height + 'px',
    visibility: 'visible', clipPath: `inset(${Math.max(0, p.top - r.top)}px ${Math.max(0, r.right - p.right)}px ${Math.max(0, r.bottom - p.bottom)}px ${Math.max(0, p.left - r.left)}px)`});
}

async function ensureFrame(child) {
  if (frames.has(child)) return frames.get(child);
  const f = {iframe: document.createElement('iframe'), loaded: false};
  frames.set(child, f);
  f.iframe.title = 'Terminal: ' + child;
  f.iframe.className = 'ws-frame';
  f.iframe.allow = 'clipboard-read; clipboard-write';
  f.iframe.inert = true;
  f.iframe.style.visibility = 'hidden';
  f.iframe.addEventListener('load', () => { f.loaded = true; watchTyping(child, f); switchTimer.finish(child, f.envType); });
  ws.frameHost.append(f.iframe);
  const res = await fetch('/api/sessions/' + encodeURIComponent(child)).catch(() => null);
  const info = res && res.ok ? await res.json().catch(() => ({})) : {};
  if (frames.get(child) !== f) return null;  // dropped while the lookup was in flight
  if (!info.port) {
    f.failed = 'Terminal unavailable: ' + (info.error || (res ? res.status : 'offline'));  // retried once it reconnects
    syncFrames();
    return null;
  }
  f.envType = info.env_type;
  rememberEnv(child, info.env_type);
  f.iframe.src = '/s/' + (info.port - 7690) + '/';
  return f;
}

function dropFrame(child) {
  const f = frames.get(child);
  if (!f) return;
  frames.delete(child);
  f.iframe.remove();  // closes its connection
  leaseEvent(child, 'blur');
  frameOrder = frameOrder.filter((n) => n !== child);
  if (warming === child) warming = null;
}

export function syncFrames() {
  if (!ws.ctx || !ws.state || !ws.frameHost || (hidden && hidden.released())) return;
  syncMax();
  const pruned = M.framePrune(frameOrder, ws.state);
  frameOrder = pruned.order;
  for (const n of pruned.evicted) dropFrame(n);
  const shown = slotShown(), phone = isPhone();
  if (phone) for (const n of M.framePhoneDrops(frameOrder, {selected: ws.selected, shown})) dropFrame(n);
  for (const n of [...frames.keys()]) if (!frameOrder.includes(n)) dropFrame(n);  // dropped before its lookup returned
  if (ws.mode === 'child' && M.frameKeep(ws.state, ws.selected) && (shown || !phone)) {
    const touched = M.frameTouch(frameOrder, ws.selected);
    frameOrder = touched.order;
    for (const n of touched.evicted) dropFrame(n);
    if (!frames.has(ws.selected)) ensureFrame(ws.selected);
  }
  const node = ws.mode === 'child' && ws.state.nodes[ws.selected];
  ws.frameNote.textContent = !node || node.kind === 'shell' ? ''
    : frames.has(ws.selected) ? frames.get(ws.selected).failed || ''
    : 'Terminal unavailable: the session is ' + (node.connection || 'not connected') + '.';
  for (const [name, f] of frames) {
    const view = M.frameView(name, {selected: ws.selected, shown});
    f.iframe.style.visibility = view === 'hidden' ? 'hidden' : 'visible';
    f.iframe.inert = view === 'hidden';
    if (view === 'hidden') leaseEvent(name, 'blur');  // switched away or covered: typing there stopped
  }
  const selected = frames.get(ws.selected);
  if (selected && selected.loaded && shown) switchTimer.finish(ws.selected, selected.envType);  // a kept terminal shows at once
  placeHost();
  if (!phone && (shown || ws.frameHost.style.width)) warm();
}

// Loads the PM's children ahead, one at a time, once the host has a size to load them at.
function warm() {
  if (warming && frames.has(warming) && !frames.get(warming).loaded) return;
  warming = null;
  const next = M.framePrewarm(ws.state, frameOrder)[0];
  if (!next) return;
  warming = next;
  frameOrder = [next, ...frameOrder];  // loaded ahead, so the least recently viewed
  ensureFrame(next).then((f) => {
    if (!f) { warming = null; return; }
    f.iframe.addEventListener('load', () => { if (warming === next) { warming = null; syncFrames(); } }, {once: true});
  });
}
