// This page as a viewer of its sessions' terminals: tells the gateway which ones it is showing, and hears
// what the other viewers show. Every terminal is a zellij client, and zellij sizes a session to its smallest
// client, so the gateway closes a hidden terminal once another viewer shows that session (docs/api.md,
// "Terminal viewers"). Until then it stays connected, and coming back to it needs no reconnect.
//
// One per page. Each part of the page that holds terminals registers and gets
//   set({name: showing})  every terminal it has or wants; showing = on screen while the page is visible
//   mayAttach(name)       whether it may connect that terminal now
//   url(path)             the terminal URL to load
// and is called back with
//   drop(name)            its terminal is gone or must go; it is still wanted
//   changed()             ask mayAttach again
// Without the gateway's support, or while its socket is down, a hidden page lets its terminals go after
// graceMs as before (hidden-release.js).
import {releaseWhenHidden} from './hidden-release.js';

const FEATURE = 'terminal-viewers';
const KEPT_MS = 25000; // the gateway forgets a viewer 30 s after its socket dropped
const RETRY_MAX_MS = 30000;
const FAILURES = 2; // connection attempts in a row before the page stops waiting for the gateway
const WAKE_MS = 10000; // a socket that ends this soon after the page shows ended while it was suspended

const randomId = () =>
  Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, '0')).join('');

// OPTIONS: graceMs, and `background`: whether a hidden page may connect again by itself. A phone may not:
// it is suspended, and connects when shown. The rest is for tests.
function createTerminalViewer({
  graceMs = 30000,
  background = true,
  doc = document,
  win = window,
  id = randomId(),
  fetch = (...a) => globalThis.fetch(...a),
  Socket = globalThis.WebSocket,
  now = Date.now,
  setTimer = setTimeout,
  clearTimer = clearTimeout,
} = {}) {
  const parts = new Set();
  let supported = null; // null until /api/info answered
  let socket = null,
    linked = false,
    failures = 0,
    retryTimer = null;
  let states = {},
    reported = '';
  let lostAt = null,
    lostWhileHidden = false,
    graceTimer = null;
  let hiddenAt = null,
    wokeAt = null; // when the page last hid, and last showed after longer than KEPT_MS
  let released = false; // hidden without the gateway's help: the terminals are gone until the page shows
  let gone = false; // after pagehide, until pageshow

  const visible = () => !gone && doc.visibilityState !== 'hidden';
  const alone = () => supported === false || (!linked && failures >= FAILURES);

  function wanted() {
    const all = {};
    for (const part of parts)
      for (const [name, showing] of Object.entries(part.terminals)) all[name] = all[name] || showing;
    return all;
  }

  // --- what the parts ask ---
  function mayAttach(name) {
    if (gone) return false;
    if (visible() && wanted()[name]) return true;
    if (alone()) return visible() || !released;
    return linked && states[name] === 'free' && (visible() || background);
  }

  function drop(name) {
    for (const part of parts) if (name in part.terminals) part.drop(name);
  }
  function dropWhere(test) {
    for (const [name, showing] of Object.entries(wanted())) if (test(showing)) drop(name);
  }
  function changed() {
    for (const part of parts) part.changed();
  }

  // --- the page hides and shows ---
  function letGo() {
    released = true;
    dropWhere(() => true);
  }
  function letGoAlone() {
    graceTimer = null;
    if (!linked && !visible() && !released) letGo();
  }
  function onShown() {
    if (graceTimer !== null) clearTimer(graceTimer);
    graceTimer = null;
    // The network that took the socket took the terminals too, and a suspended one can't tell.
    if (lostWhileHidden) dropWhere(() => true);
    released = lostWhileHidden = false;
    wokeAt = hiddenAt !== null && now() - hiddenAt >= KEPT_MS ? now() : null;
    hiddenAt = null;
    connectSoon();
    report();
    changed();
  }
  function onVisibility() {
    if (visible()) {
      onShown();
      return;
    }
    hiddenAt = now();
    report();
  }
  function onPageHide() {
    if (gone) return;
    gone = true;
    send({}); // so the page stops counting now, not when the gateway gives up on it
    letGo();
    disconnect();
  }
  function onPageShow() {
    if (!gone) return;
    gone = false;
    if (visible()) onShown();
    else connect();
  }

  // --- the gateway's socket ---
  function send(terminals) {
    if (socket && socket.readyState === 1) socket.send(JSON.stringify({terminals}));
  }
  function report() {
    if (!socket || socket.readyState !== 1) return;
    const terminals = Object.fromEntries(
      Object.entries(wanted()).map(([name, showing]) => [name, visible() && showing]),
    );
    const text = JSON.stringify(terminals);
    if (text === reported) return;
    reported = text;
    send(terminals);
  }

  async function connect() {
    if (retryTimer !== null) clearTimer(retryTimer);
    retryTimer = null;
    if (gone || socket || supported === false) return;
    if (supported === null) {
      const known = await askSupport();
      if (gone || socket || supported !== null) return;
      if (known === null) {
        failed();
        return;
      }
      supported = known;
      if (!supported) {
        changed();
        return;
      }
    }
    open();
  }
  // Whether the gateway tracks viewers; null when it did not answer. A gateway without /api/info has none.
  async function askSupport() {
    const res = await fetch('/api/info').catch(() => null);
    if (res && res.status === 404) return false;
    const info = res && res.ok ? await res.json().catch(() => null) : null;
    return info ? (info.features || []).includes(FEATURE) : null;
  }

  function open() {
    let mine;
    try {
      mine = new Socket(
        (win.location.protocol === 'https:' ? 'wss://' : 'ws://') + win.location.host + '/api/viewers?viewer=' + id,
      );
    } catch {
      failed();
      return;
    }
    socket = mine;
    reported = '';
    mine.onopen = () => {
      if (socket === mine) report();
    };
    mine.onmessage = (e) => {
      if (socket === mine) onMessage(JSON.parse(e.data));
    };
    mine.onclose = () => {
      if (socket === mine) onLost();
    };
  }

  function onMessage(message) {
    const relinked = !linked && lostAt !== null;
    const forgotten = relinked && now() - lostAt >= KEPT_MS;
    linked = true;
    failures = 0;
    lostAt = null;
    states = message.terminals;
    for (const name of message.closed) drop(name);
    if (forgotten) dropWhere((showing) => !(visible() && showing)); // the gateway closed those it knew as hidden
    changed();
  }

  function onLost() {
    socket = null;
    states = {};
    if (linked) lostAt = now();
    linked = false;
    if (!visible()) {
      lostWhileHidden = true;
      if (graceMs <= 0) letGoAlone();
      else if (graceTimer === null) graceTimer = setTimer(letGoAlone, graceMs);
    } else if (diedInSleep()) {
      wokeAt = null;
      dropWhere(() => true);
      changed();
    }
    failed();
  }
  // A suspended page hears that its sockets ended only once it runs again. The gateway may have closed its
  // terminals since, and forgotten to whom to say so.
  function diedInSleep() {
    return wokeAt !== null && now() - wokeAt < WAKE_MS;
  }
  function failed() {
    failures++;
    if (retryTimer === null)
      retryTimer = setTimer(
        () => {
          retryTimer = null;
          connect();
        },
        Math.min(RETRY_MAX_MS, 500 * 2 ** failures),
      );
    if (failures === FAILURES) changed();
  }
  // Shown again: don't sit out the rest of a long wait.
  function connectSoon() {
    if (!socket) connect();
  }
  function disconnect() {
    if (retryTimer !== null) clearTimer(retryTimer);
    if (graceTimer !== null) clearTimer(graceTimer);
    retryTimer = graceTimer = null;
    const old = socket;
    socket = null;
    linked = false;
    states = {};
    if (old) old.close();
  }

  const hidden = releaseWhenHidden({graceMs, doc, win, setTimer, clearTimer, release: letGoAlone, restore() {}});
  doc.addEventListener('visibilitychange', onVisibility);
  win.addEventListener('pagehide', onPageHide);
  win.addEventListener('pageshow', onPageShow);
  connect();

  return {
    id,
    register({drop, changed}) {
      const part = {terminals: {}, drop, changed};
      parts.add(part);
      return {
        set(terminals) {
          part.terminals = terminals;
          report();
        },
        mayAttach,
        url: (path) => (supported === false ? path : path + (path.includes('?') ? '&' : '?') + 'viewer=' + id),
      };
    },
    dispose() {
      hidden.dispose();
      doc.removeEventListener('visibilitychange', onVisibility);
      win.removeEventListener('pagehide', onPageHide);
      win.removeEventListener('pageshow', onPageShow);
      disconnect();
      gone = true;
      parts.clear();
    },
  };
}

export {createTerminalViewer};
