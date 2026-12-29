// The needs-you count and attention events on every dashboard page. One shared worker holds the
// gateway-wide stream for all tabs; where shared workers are missing (most phones) the page holds it.
// mountChrome() puts the count in a plain page's title and favicon; a page with its own (the session
// page) subscribes with onAttention() and draws them itself. Each attention event (an entry into needs)
// shows a browser notification while the tab is in the background.
import {createFeed} from './attention-feed-core.js';
import {titleWith, notification, faviconSvg} from './attention-feed-model.js';

const listeners = new Set();
let started = false;
let current = -1;

const tabActive = () => document.visibilityState === 'visible' && document.hasFocus();
// The same per-browser switch the agents widget sets (localStorage devbox.notify).
const notifyOn = () => {
  try {
    return JSON.parse(localStorage.getItem('devbox.notify') ?? 'true') !== false;
  } catch {
    return true;
  }
};

function notify(event) {
  if (!('Notification' in window) || Notification.permission !== 'granted' || !notifyOn() || tabActive()) return;
  const n = notification(event);
  const shown = new Notification(n.title, {
    body: n.body,
    tag: n.tag,
    icon: 'data:image/svg+xml,' + encodeURIComponent(faviconSvg(1)),
  });
  shown.onclick = () => {
    window.focus();
    window.open(n.url, '_blank', 'noopener');
    shown.close();
  };
}

function deliver(msg) {
  if ('count' in msg) current = msg.count;
  if (msg.event) notify(msg.event);
  for (const listen of listeners) {
    try {
      listen(msg);
    } catch (e) {
      console.error(e);
    }
  }
}

function inPage() {
  createFeed(deliver, window);
}

function start() {
  if (started) return;
  started = true;
  if (typeof SharedWorker !== 'function') return inPage();
  try {
    const worker = new SharedWorker(new URL('./attention-worker.js', import.meta.url), {
      type: 'module',
      name: 'devbox-attention',
    });
    worker.onerror = () => {
      worker.port.close();
      inPage();
    };
    worker.port.onmessage = (e) => deliver(e.data);
    worker.port.start();
    addEventListener('pagehide', () => worker.port.postMessage('bye'));
  } catch {
    inPage();
  }
}

// Calls LISTEN({count}) now (once known) and on every change, and LISTEN({event}) for each attention
// event. Returns the unsubscribe function.
export function onAttention(listen) {
  listeners.add(listen);
  start();
  if (current >= 0) listen({count: current});
  return () => listeners.delete(listen);
}

// For a page with no title or favicon logic of its own: "(3) <title>" and the devbox mark with a dot.
export function mountChrome() {
  let link = document.querySelector('link[rel="icon"]');
  if (!link) {
    link = document.createElement('link');
    link.rel = 'icon';
    document.head.appendChild(link);
  }
  const draw = (n) => {
    document.title = titleWith(document.title, n);
    link.href = 'data:image/svg+xml,' + encodeURIComponent(faviconSvg(n));
  };
  draw(0);
  return onAttention((msg) => {
    if ('count' in msg) draw(msg.count);
  });
}
