import {M, ws} from './state.js';

let tabAt = 0;  // when Tab was last pressed on this page: moving focus into a terminal by keyboard is allowed
let focusedFrame = null;  // the frame the user put focus in, until it loses focus

// --- typing: the selected terminal is live, and typing into it holds the child's lease -------
// A key or a tap in the terminal takes this tab's user-typing lease, and it is dropped after a short
// idle or when the terminal loses focus (M.typingLease has the timing). While anyone holds it, the
// child's message nudges wait and other tabs pause its prompt buttons. Several tabs may hold it at
// once. Taking it is audited once per burst of typing.
export const leaseEvent = (child, event) => ws.leases.event(child, event);
export const holding = (child) => ws.leases.holding(child);

// Keys and taps in a terminal frame never reach this document. The frame is same-origin, so this
// listens inside it, again on each load (a reconnect is a new document). The soft keyboard on a
// phone may send only input events.
export function watchTyping(child, f) {
  try {
    const win = f.iframe.contentWindow, doc = win.document;
    let touchedAt = 0;
    const active = () => leaseEvent(child, 'key');
    for (const type of ['keydown', 'input']) doc.addEventListener(type, active, true);
    doc.addEventListener('pointerdown', () => { touchedAt = Date.now(); active(); }, true);
    doc.addEventListener('focusin', () => {
      if (f.iframe.inert || (!holding(child) && focusUnasked(touchedAt))) { refuseFocus(f, doc); return; }
      focusedFrame = f;
      ws.frameHost.dataset.focus = '';
    }, true);
    win.addEventListener('blur', () => setTimeout(() => {  // after a refused steal has handed focus back
      if (document.activeElement === f.iframe && document.hasFocus()) return;
      if (focusedFrame === f) { focusedFrame = null; delete ws.frameHost.dataset.focus; }
      leaseEvent(child, 'blur');
    }));
    if (document.activeElement === f.iframe && (f.iframe.inert || focusUnasked(0))) refuseFocus(f, doc);  // focused while it loaded
  } catch {}  // not reachable: it takes no lease
}

// ttyd focuses its terminal when its socket opens, on the first load and on every reconnect, even in
// a hidden (inert) frame that is loading ahead. Only a click or tap in the shown frame, or Tab from
// the page, may focus it; otherwise a terminal that just (re)connected would take a stray key meant
// for the page, or the keys of the terminal the user is typing into.
const focusUnasked = (touchedAt) => Date.now() - Math.max(touchedAt, tabAt) > 1500;

function refuseFocus(f, doc) {
  if (doc.activeElement && doc.activeElement.blur) doc.activeElement.blur();
  f.iframe.blur();
  if (focusedFrame && focusedFrame !== f) focusedFrame.iframe.focus();  // back to where the user was
}

// The one typing signal: a chip in the header. Its slot is always there (hidden, not removed),
// so it never moves the layout.
export function syncChip() {
  if (!ws.typingChip || !ws.state || !ws.selected) return;
  const t = M.typing(ws.state.nodes[ws.selected], ws.typingHolder, holding(ws.selected));
  ws.typingChip.textContent = t.chip || '⌨ typing';
  ws.typingChip.classList.toggle('accent', t.mine);
  ws.typingChip.style.visibility = t.chip ? 'visible' : 'hidden';
  ws.typingChip.title = t.note || (t.mine ? 'Your keys go to this child; its message nudges wait until you stop.' : '');
}

addEventListener('pagehide', () => ws.leases.releaseAll());
document.addEventListener('keydown', (e) => { if (e.key === 'Tab') tabAt = Date.now(); }, true);
