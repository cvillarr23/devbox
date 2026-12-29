import {create as createLeases} from '../ui/terminal/typing-lease.js';
import {resolveMode} from '../ui/terminal/client-mode.js';
import {createTerminalViewer} from '../ui/terminal/terminal-viewer.js';
import {mount as mountBrowserPanel} from '../ui/terminal/browser-panel.js';
import {onAttention} from '../ui/app/attention-feed.js';
import {titleWith} from '../ui/app/attention-feed-model.js';
import {h, render} from 'preact';
import {LifecycleStrip} from '../ui/base/attention.js';
import {ExternalLinks} from '../ui/base/links.js';
import {cardPr} from '../ui/session/home-model.js';
import {startErrorReports} from '../ui/app/error-reports.js';
startErrorReports();

// The release-tagged /static/ prefix this script was served under, so its imports share the page's modules.
const ASSET = new URL('../', import.meta.url).pathname;
const NAME = decodeURIComponent(location.pathname.split('/').filter(Boolean)[1] || '');

// Android can resize only the visual viewport when its keyboard opens.
// Size the outer layout first so the iframe receives the actual remaining area.
function fitViewport() {
  document.body.style.height = `${window.visualViewport?.height ?? innerHeight}px`;
}
window.visualViewport?.addEventListener('resize', fitViewport);
addEventListener('resize', fitViewport);
fitViewport();

// Per-viewer UI state only (sidebar open/width). Widget layout and folds live in the session's meta.
const prefs = {
  get(k, d) {
    try {
      const v = localStorage.getItem('devbox.' + k);
      return v === null ? d : JSON.parse(v);
    } catch {
      return d;
    }
  },
  set(k, v) {
    try {
      localStorage.setItem('devbox.' + k, JSON.stringify(v));
    } catch {}
  },
};

async function api(path, opts = {}) {
  const init = {method: opts.method || 'GET', headers: {}};
  if (opts.body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(opts.body);
  }
  const res = await fetch('/api/sessions/' + encodeURIComponent(NAME) + path, init);
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  return {ok: res.ok, status: res.status, data};
}

// --- widget registry -----------------------------------------------------
// A widget is a file in web/widgets/ that calls devbox.registerWidget({...});
// the dashboard lists that directory, so adding one needs no other edit.
const widgets = [];
const metaListeners = new Set();
let meta = {};
let metaGen = 0;
let metaWrites = Promise.resolve();
const term = document.getElementById('term');
// A terminal covered by the phone's Widgets tab is inert, so nothing typed there reaches it.
const focusTerminal = () => {
  if (term.inert) return;
  try {
    term.contentWindow.focus();
  } catch {}
  term.focus();
};

// This tab's typing leases: typing in this page's own terminal holds this session's, so its message
// nudges wait; the PM workspace takes its children's through the same holder.
const leases = createLeases({
  holder: 'tab-' + ((crypto.randomUUID && crypto.randomUUID()) || Math.random()),
  via: NAME,
});
term.addEventListener('load', () => leases.watchFrame(NAME, term));
addEventListener('pagehide', () => leases.releaseAll());

// This page as a viewer of its terminals: a hidden page keeps them until another viewer shows the session
// (see terminal-viewer.js). A phone or tablet is suspended in the background, so it lets go at once when the
// gateway can't tell, and never connects while hidden.
const touch = matchMedia('(pointer: coarse)').matches;
const viewer = createTerminalViewer({graceMs: touch ? 0 : 30000, background: !touch});

// The page's own terminal. The workspace and the browser panel cover it by making it hidden or inert.
const ownTerminal = (() => {
  let url = null,
    loaded = false;
  const part = viewer.register({
    drop: () => {
      loaded = false;
      term.src = 'about:blank';
    },
    changed: () => sync(),
  });
  // Without a layout box it would load at a small size and shrink the session for its other viewers.
  const mayLoad = () => url && !loaded && !term.hidden && part.mayAttach(NAME);
  function sync() {
    part.set({[NAME]: !term.hidden && !term.inert});
    if (!mayLoad()) return;
    loaded = true;
    term.src = part.url(url);
  }
  const reload = () => {
    loaded = false;
    sync();
  };
  new MutationObserver(sync).observe(term, {attributes: true, attributeFilter: ['hidden', 'inert']});
  return {
    open(next) {
      url = next;
      reload();
    },
    reload,
  };
})();

window.devbox = {
  registerWidget(w) {
    if (!w || !w.id || (typeof w.mount !== 'function' && typeof w.component !== 'function'))
      throw new Error('registerWidget needs {id, mount} or {id, component}');
    widgets.push(w);
  },
};

// The ctx every widget shares; the widget host gives each widget its own on top of it, which
// undoes the widget's subscriptions when it unmounts.
const ctx = {
  session: NAME,
  get meta() {
    return {...meta};
  },
  api,
  // Writes go one at a time, so each response is applied in the order the server stored them and
  // an older snapshot can't land after a newer one.
  setMeta(patch) {
    const run = async () => {
      const r = await api('/meta', {method: 'PATCH', body: patch});
      if (!r.ok) throw new Error((r.data && r.data.error) || 'save failed');
      metaGen++;
      applyMeta(r.data);
      return r.data;
    };
    const result = metaWrites.then(run, run);
    metaWrites = result.catch(() => {});
    return result;
  },
  // Reads the stored meta again (title, work item, PRs can change outside this page) and applies it.
  // A read that a newer write or read overtook is dropped, so it can't bring back old values.
  async refreshMeta() {
    const mine = ++metaGen;
    const r = await api('/meta');
    if (!r.ok) throw new Error((r.data && r.data.error) || 'could not read the session');
    r.fresh = mine === metaGen; // false: a newer read or write overtook this one, so the page may hold newer meta
    if (r.fresh) applyMeta(r.data);
    return r;
  },
  onMetaChange(cb) {
    metaListeners.add(cb);
    return () => {
      metaListeners.delete(cb);
    };
  },
  // Agent status (Claude Code / Codex hooks via devbox-status):
  // {state: idle|working|waiting|done, agents: [{pane, agent, state, since, acked}]}
  get status() {
    return JSON.parse(JSON.stringify(status));
  },
  onStatusChange(cb) {
    statusListeners.add(cb);
    return () => {
      statusListeners.delete(cb);
    };
  },
  // Widget state (GET/PATCH ctx.api('/widgets/<name>')): cb(rev) runs once with the current rev
  // and again each time the record changes. Each of these three returns a function that stops it.
  watchWidget,
  prefs,
  focusTerminal,
};

// --- widget state: one shared poll of every widget's rev ------------------
// While the tab is visible, GET /widgets about every 1.5 s and call the watchers of each widget
// whose rev moved, so a change from an agent or another tab shows within about 2 s.
const WIDGET_POLL_MS = 1500;
const widgetWatchers = {}; // widget -> Set of callbacks
const widgetRevs = {};
let widgetTimer = null;
let widgetPolling = false; // one request at a time, so an older answer never lands after a newer one

function watchWidget(name, cb) {
  (widgetWatchers[name] = widgetWatchers[name] || new Set()).add(cb);
  if (name in widgetRevs) callWidgetWatcher(cb, widgetRevs[name]);
  if (!widgetTimer) {
    widgetTimer = setInterval(pollWidgetRevs, WIDGET_POLL_MS);
    pollWidgetRevs();
  }
  return () => {
    widgetWatchers[name].delete(cb);
    if (!hasWidgetWatchers()) {
      clearInterval(widgetTimer);
      widgetTimer = null;
    }
  };
}

const hasWidgetWatchers = () => Object.values(widgetWatchers).some((set) => set.size);

async function pollWidgetRevs() {
  if (document.hidden || widgetPolling) return;
  widgetPolling = true;
  let r;
  try {
    r = await api('/widgets');
  } catch {
    return;
  } finally {
    widgetPolling = false;
  }
  if (!r.ok || !r.data || !r.data.widgets) return;
  for (const [name, info] of Object.entries(r.data.widgets)) {
    if (widgetRevs[name] === info.rev) continue;
    widgetRevs[name] = info.rev;
    for (const cb of widgetWatchers[name] || []) callWidgetWatcher(cb, info.rev);
  }
}

function callWidgetWatcher(cb, rev) {
  try {
    cb(rev);
  } catch (e) {
    console.error(e);
  }
}
document.addEventListener('visibilitychange', () => {
  if (widgetTimer && !document.hidden) pollWidgetRevs();
});

function applyMeta(m) {
  meta = m;
  const title = m.title || NAME;
  document.getElementById('h-title').textContent = title;
  document.getElementById('h-name').textContent = m.title ? NAME : '';
  document.documentElement.style.setProperty('--session-color', m.color || 'var(--line)');
  renderChrome();
  for (const cb of metaListeners) {
    try {
      cb({...m});
    } catch (e) {
      console.error(e);
    }
  }
}

// --- agent status: favicon badge, title prefix and needs-you count, ack ------
// Browser notifications come from attention-feed.js: one per session entering needs, on every page.
const STATUS_PREFIX = {working: '⏳ ', waiting: '❗ ', done: '✓ '};
const statusListeners = new Set();
let status = {state: 'idle', agents: []};
let statusLoaded = false;
let spinFrame = 0;
let doneTimer = null;
let needsCount = 0;
const tabActive = () => document.visibilityState === 'visible' && document.hasFocus();

// SVG favicons don't animate, so "working" is redrawn frame by frame. NEEDS (sessions that need you,
// anywhere) adds an amber dot at the top left, unless this session's own badge already says waiting.
function iconSvg(color, state, frame, needs) {
  let dot = `<circle cx="16" cy="16" r="14" fill="${color}"/>`;
  let badge = '';
  if (state === 'working') {
    dot = `<circle cx="16" cy="16" r="9" fill="${color}"/>`;
    badge =
      `<circle cx="16" cy="16" r="13" fill="none" stroke="${color}" stroke-opacity=".35" stroke-width="4"/>` +
      `<circle cx="16" cy="16" r="13" fill="none" stroke="#e5e7eb" stroke-width="4" stroke-linecap="round"` +
      ` stroke-dasharray="22 60" transform="rotate(${frame * 45} 16 16)"/>`;
  } else if (state === 'waiting') {
    badge =
      '<circle cx="23" cy="23" r="9" fill="#f59e0b" stroke="#111" stroke-width="2"/>' +
      '<rect x="21.6" y="17" width="2.8" height="7.5" rx="1.2" fill="#111"/><circle cx="23" cy="27.6" r="1.6" fill="#111"/>';
  } else if (state === 'done') {
    badge =
      '<circle cx="23" cy="23" r="9" fill="#22c55e" stroke="#111" stroke-width="2"/>' +
      '<path d="M18.5 23.2l3 3 5.5-6" fill="none" stroke="#111" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>';
  }
  const elsewhere =
    needs > 0 && state !== 'waiting'
      ? '<circle cx="7" cy="7" r="6" fill="#f59e0b" stroke="#111" stroke-width="2"/>'
      : '';
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">${dot}${badge}${elsewhere}</svg>`;
}

function renderChrome() {
  document.title = titleWith((STATUS_PREFIX[status.state] || '') + (meta.title || NAME), needsCount);
  const svg = iconSvg(meta.color || '#4b5563', status.state, spinFrame, needsCount);
  document.getElementById('favicon').href = 'data:image/svg+xml,' + encodeURIComponent(svg);
}
onAttention((msg) => {
  if ('count' in msg && msg.count !== needsCount) {
    needsCount = msg.count;
    renderChrome();
  }
});
setInterval(() => {
  if (status.state !== 'working') return;
  spinFrame = (spinFrame + 1) % 8;
  renderChrome();
}, 250);

// --- observability links of a session on a Kubernetes target, under the header ----------------
function drawLinks(entry) {
  const box = document.getElementById('h-links');
  const links = (entry && entry.links) || [];
  box.hidden = !links.length;
  render(box.hidden ? null : h(ExternalLinks, {links, label: 'Observability'}), box);
}

// --- lifecycle strip: the session's workflow steps and one line per PR, under the header ------
let lifeTicket = 0;
function drawLifecycle(entry) {
  const box = document.getElementById('h-life');
  const att = entry && entry.attention;
  const prs = ((entry && entry.pr_list) || []).map(cardPr).filter(Boolean);
  box.hidden = !(att && att.steps && att.steps.length);
  render(box.hidden ? null : h(LifecycleStrip, {att, prs, list: true}), box);
}
// Re-read while the page is visible; a slower answer never replaces a newer one.
async function refreshLifecycle() {
  if (document.hidden) return;
  const mine = ++lifeTicket;
  const r = await api('').catch(() => null);
  if (mine !== lifeTicket || !r || !r.ok) return;
  drawLinks(r.data);
  drawLifecycle(r.data);
}

// --- reconnect -----------------------------------------------------------
// Reload the terminal iframe (xterm or the mobile client) so it attaches to a
// freshly started ttyd. Assigned once the client mode is known.
let reloadTerminal = () => {};
let reconnecting = false;
let autoTried = false;
let lastFailure = 0;
let reconnectError = '';
const reconnectBtn = document.getElementById('reconnect-btn');
const autoReconnectOn = () => prefs.get('autoReconnect', true) !== false;

function renderConnection(next) {
  const down = next.connection !== 'connected';
  const el = document.getElementById('connection-status');
  el.textContent = reconnecting ? 'Reconnecting…' : !down ? '' : reconnectError || 'Disconnected';
  reconnectBtn.hidden = !down && !reconnecting;
  reconnectBtn.disabled = reconnecting;
}

async function reconnect() {
  if (reconnecting) return;
  reconnecting = true;
  reconnectError = '';
  renderConnection(status);
  try {
    const r = await api('/reconnect', {method: 'POST', body: {}});
    const msg = (r.data && r.data.error) || (typeof r.data === 'string' ? r.data : '');
    if (r.ok || /already connected/i.test(msg)) {
      status = {...status, connection: 'connected'};
      reloadTerminal();
      dispatchEvent(new Event('devbox:reconnected'));
    } else {
      reconnectError = msg || 'Reconnect failed (' + r.status + ')';
      lastFailure = Date.now();
    }
  } catch (e) {
    reconnectError = 'Reconnect failed: ' + ((e && e.message) || e);
    lastFailure = Date.now();
  }
  reconnecting = false;
  renderConnection(status);
  pollStatus();
}
reconnectBtn.onclick = reconnect;

// Once per page load on the first status poll, then again when the tab becomes
// visible, unless an attempt failed in the last 30s. No retry loop.
function maybeAutoReconnect(onOpen) {
  if (!autoReconnectOn() || reconnecting || status.connection === 'connected') return;
  if (onOpen) {
    if (autoTried) return;
    autoTried = true;
  } else if (Date.now() - lastFailure < 30000) return;
  reconnect();
}
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible' && statusLoaded) maybeAutoReconnect(false);
});

// The context-cost badge in the top bar: the same tones and wording as ContextBadge (ui/base/badge.js).
function renderContext(usage) {
  const el = document.getElementById('context-status');
  const level = usage && usage.level;
  el.hidden = !level;
  if (!level) return;
  const cost =
    typeof usage.turn_cost === 'number' ? (usage.turn_cost < 0.01 ? '<$0.01' : '$' + usage.turn_cost.toFixed(2)) : null;
  el.className = 'dx-badge ' + (level === 'high' ? 'bad' : 'waiting');
  el.textContent = 'Context ' + usage.pct + '%' + (cost ? ' · ' + cost + '/turn' : '');
  el.title =
    'Context is ' +
    usage.pct +
    '% of the window' +
    (cost ? '; every further turn costs at least ' + cost : '') +
    (level === 'high' ? '. Hand off to a new session.' : '. Consider handing off to a new session.');
}

// "Waiting on CI" in the top bar while the agent's `devbox wait-ci` is pending; the status poll refreshes the time.
function renderCiWait(ciWait) {
  const el = document.getElementById('ci-wait-status');
  el.hidden = !ciWait;
  if (!ciWait) return;
  const m = typeof ciWait.since === 'number' ? Math.max(0, Math.floor((Date.now() / 1000 - ciWait.since) / 60)) : null;
  const waited =
    m === null ? '' : m < 1 ? 'under a minute' : m < 60 ? m + 'm' : Math.floor(m / 60) + 'h ' + (m % 60) + 'm';
  el.className = 'dx-badge';
  el.textContent = 'Waiting on CI · ' + ciWait.ref.split('/').pop() + (waited ? ' · ' + waited : '');
  el.title = 'Waiting on CI for ' + ciWait.ref + (waited ? ' for ' + waited : '');
}

function setStatus(next) {
  status = next;
  renderConnection(next);
  renderContext(next.usage);
  renderCiWait(next.ci_wait);
  const unread = document.getElementById('unread-status');
  unread.hidden = !next.unread;
  unread.textContent = next.unread ? '✉ ' + next.unread : '';
  unread.style.cursor = 'pointer';
  unread.onclick = () =>
    window.devboxWorkspace && window.devboxWorkspace.openMessages && window.devboxWorkspace.openMessages(null);
  unread.title = next.unread + ' unread devbox message' + (next.unread === 1 ? '' : 's') + ' (devbox-msg inbox)';
  const first = !statusLoaded;
  statusLoaded = true;
  renderChrome();
  for (const cb of statusListeners) {
    try {
      cb(ctx.status);
    } catch (e) {
      console.error(e);
    }
  }
  maybeAck(false);
  if (first) maybeAutoReconnect(true);
}

async function pollStatus() {
  try {
    const r = await api('/status');
    if (r.ok) setStatus(r.data);
    // The session handed over (devbox succeed): follow it to its successor's page.
    else if (r.status === 404 && r.data && r.data.successor)
      location.replace('/view/' + encodeURIComponent(r.data.successor) + location.search);
  } catch {}
}

// "done" is an unread marker: it clears once the tab has been looked at -
// straight away when you come back to the tab, or after 5s if it finished
// while you were already watching.
function maybeAck(tabJustShown) {
  if (status.state !== 'done') {
    clearTimeout(doneTimer);
    doneTimer = null;
    return;
  }
  if (!tabActive()) return;
  if (tabJustShown) {
    ackDone();
    return;
  }
  if (!doneTimer) {
    doneTimer = setTimeout(() => {
      doneTimer = null;
      if (tabActive() && status.state === 'done') ackDone();
    }, 5000);
  }
}
async function ackDone() {
  const r = await api('/status/ack', {method: 'POST', body: {}});
  if (r.ok) setStatus(r.data);
}
document.addEventListener('visibilitychange', () => maybeAck(document.visibilityState === 'visible'));
addEventListener('focus', () => maybeAck(true));

// Widget files load as modules, so a component widget can import from devbox/ui. A widget or a
// host that fails to load shows in the sidebar and leaves the rest of the page running.
let widgetHost = null;
async function startWidgets() {
  const stack = document.getElementById('widget-stack');
  try {
    const list = await (await fetch('/api/widgets')).json();
    for (const f of list) {
      try {
        await import(ASSET + 'widgets/' + encodeURIComponent(f));
      } catch (e) {
        console.error('failed to load widget', f, e);
      }
    }
    const order = (w) => (typeof w.order === 'number' ? w.order : 100);
    widgets.sort((a, b) => order(a) - order(b));
    const host = await import(ASSET + 'pages/widget-host.js');
    widgetHost = host.startWidgetHost(stack, {
      widgets,
      base: ctx,
      onBadge: showNeedsCount,
      level: workspaceOn ? 'pm' : 'worker',
    });
  } catch (e) {
    console.error(e);
    const box = document.createElement('div');
    box.className = 'dx-legacy';
    const div = document.createElement('div');
    div.className = 'widget-error';
    div.textContent = 'Widgets failed to load: ' + ((e && e.message) || e);
    box.append(div);
    stack.replaceChildren(box);
  }
}

// --- panes: rail | terminal | widgets (pages/panes.js) ----------------------
// Layout, widths, folds, the rail's peek and the widgets drawer, remembered per browser.
const byId = (id) => document.getElementById(id);
const panesReady = import(ASSET + 'pages/panes.js').then((m) =>
  m.startPanes({
    prefs,
    onFocusTerminal: focusTerminal,
    els: {
      app: byId('app'),
      rail: byId('ws-rail'),
      sidebar: byId('sidebar'),
      railSplit: byId('rail-split'),
      sideSplit: byId('side-split'),
      widgetsBtn: byId('widgets-btn'),
      closeBtn: byId('close-btn'),
      openBtn: byId('open-btn'),
    },
  }),
);
panesReady.catch((e) => console.error('failed to load the pane layout', e));

// Phone: Terminal and Widgets are two tabs. Widgets stay mounted, so fold state and polling carry on.
function showPhoneTab(tab) {
  document.body.classList.toggle('sv-widgets', tab === 'widgets');
  term.inert = tab === 'widgets';
  for (const b of document.querySelectorAll('#sv-tabs .ws-tab')) {
    if (b.dataset.tab === tab) b.setAttribute('aria-current', 'page');
    else b.removeAttribute('aria-current');
  }
}
function setPhoneTab(tab) {
  showPhoneTab(tab);
  prefs.set('phoneTab', tab);
  const browser = document.getElementById('browser-panel');
  if (!browser.hidden) document.getElementById('browser-hide').click();
  if (tab === 'terminal') focusTerminal();
}
for (const b of document.querySelectorAll('#sv-tabs .ws-tab')) b.onclick = () => setPhoneTab(b.dataset.tab);
const phoneWidth = matchMedia('(max-width:700px)');
if (phoneWidth.matches) setPhoneTab(prefs.get('phoneTab', 'terminal'));
// Widening past the phone layout drops the phone-only Widgets state, so the desktop terminal takes input again.
phoneWidth.addEventListener('change', () => {
  if (phoneWidth.matches) {
    // A PM workspace keeps its own tab state; and narrowing leaves an open browser panel alone.
    if (!document.body.classList.contains('ws')) showPhoneTab(prefs.get('phoneTab', 'terminal'));
    return;
  }
  document.body.classList.remove('sv-widgets');
  term.inert = !document.getElementById('browser-panel').hidden && !document.body.classList.contains('ws');
  window.dispatchEvent(new Event('devbox:phone-tab'));
});
function showNeedsCount(id, badge) {
  if (id !== 'needs') return;
  const n = badge && parseInt(badge.text, 10);
  document.getElementById('sv-count').textContent = n ? String(n) : '';
  document.getElementById('widgets-count').textContent = n ? String(n) : '';
  window.devboxNeedsOpen = n || 0;
  window.dispatchEvent(new Event('devbox:needs-count'));
}

// --- PM workspace --------------------------------------------------------
// A session with children (or ?workspace=1, or ?child=) gets the rail; any other page is unchanged.
const query = new URLSearchParams(location.search);
const validName = (n) => /^[A-Za-z0-9_-]{1,64}$/.test(n || '');
(function backChip() {
  const from = query.get('from');
  if (!validName(from)) return;
  const chip = document.getElementById('back-chip');
  chip.href = '/view/' + encodeURIComponent(from) + '?child=' + encodeURIComponent(NAME);
  chip.textContent = '← Back to ' + from;
  chip.hidden = false;
})();

let workspaceOn = false;
// Resolves true once the workspace is up. A failure leaves the page as it was, with the PM view button back and the error shown.
async function activateWorkspace() {
  if (workspaceOn) return true;
  workspaceOn = true;
  let panes = null;
  try {
    await import(ASSET + 'pm-workspace/index.js'); // the workspace's ES modules; it sets window.devboxWorkspace
    if (widgetHost) widgetHost.setLevel('pm');
    document.getElementById('pm-view-btn').hidden = true;
    panes = await panesReady.catch(() => null); // without them the rail stays full width, as before
    const rail = document.getElementById('ws-rail');
    rail.hidden = false;
    document.getElementById('ws-toggle').classList.add('on');
    document.getElementById('ws-toggle').onclick = () => document.body.classList.toggle('ws-open');
    document.body.classList.add('ws');
    if (panes) panes.setHasRail(true);
    devboxWorkspace.start({
      pm: NAME,
      prefs,
      panes,
      clientMode: () => window.devboxCurrentMode,
      rail,
      tabs: document.getElementById('ws-tabs'),
      pane: document.getElementById('ws-pane'),
      term,
      leases,
      viewer,
      panel: document.getElementById('browser-panel'),
      showBrowser: () => document.getElementById('browser-toggle').click(),
      hideBrowser: () => document.getElementById('browser-hide').click(),
      onMode: (m) => {
        document.body.classList.remove('ws-open');
        if (panes) panes.closePeek();
        if (m === 'pm') focusTerminal();
      },
    });
    return true;
  } catch (e) {
    workspaceFailed(e, panes);
    return false;
  }
}
// Undo what activation had done so far, so the button can try again, and say why it failed.
function workspaceFailed(e, panes) {
  console.error('PM workspace failed to start', e);
  workspaceOn = false;
  if (widgetHost) widgetHost.setLevel('worker');
  document.body.classList.remove('ws', 'ws-open');
  document.getElementById('ws-rail').hidden = true;
  document.getElementById('ws-toggle').classList.remove('on');
  if (panes) panes.setHasRail(false);
  document.getElementById('pm-view-btn').hidden = false;
  document.getElementById('session-menu-error').textContent = 'The PM view did not start: ' + ((e && e.message) || e);
}
// A session without children gets the rail from the PM view button; the choice is remembered per session.
const pmViewKey = () => 'pmView.' + NAME;
document.getElementById('pm-view-btn').onclick = async () => {
  if (await activateWorkspace()) prefs.set(pmViewKey(), true);
};
// The session's own ⋯ menu: Hand off (typed to the agent as the user), Restart and Kill. It is the page you are on, so no Open or Terminal.
let sessionMenuModule = null;
async function drawSessionMenu(s) {
  const error = document.getElementById('session-menu-error');
  sessionMenuModule = sessionMenuModule || (await import(ASSET + 'ui/session/session-actions.js'));
  sessionMenuModule.mount(document.getElementById('session-menu'), {
    session: {...s, name: NAME},
    hide: ['open', 'terminal'],
    beforeInput: () => leases.event(NAME, 'blur'), // this tab's own typing must not make the request busy
    onChanged: () => {
      error.textContent = '';
      reloadTerminal();
    },
    onKilled: () => {
      location.href = '/';
    },
    onError: (message) => {
      error.textContent = message;
    },
  });
}
async function watchForChildren() {
  if (workspaceOn) return;
  if (query.get('workspace') === '1' || validName(query.get('child')) || prefs.get(pmViewKey(), false)) {
    await activateWorkspace();
    return;
  }
  try {
    const r = await api('/tree?depth=0');
    const root = (r.ok && r.data.nodes[NAME]) || {};
    // Children, or a work manager's board that outlived its last PM.
    if ((root.children || []).length || ((root.widget_revs || {}).board || 0) > 0) {
      await activateWorkspace();
      return;
    }
  } catch {}
  // Shown only now, so a session with children never flashes it.
  document.getElementById('pm-view-btn').hidden = false;
  setTimeout(watchForChildren, 15000);
}

// --- boot ----------------------------------------------------------------
(async () => {
  const r = await api('');
  if (!r.ok) {
    document.body.textContent = 'No such session: ' + NAME;
    return;
  }
  const s = r.data;
  drawSessionMenu(s);
  metaListeners.add((m) => drawSessionMenu({...s, ...m}));
  const selector = document.getElementById('client-mode');
  const validModes = ['auto', 'desktop', 'mobile'];
  const queryMode = new URLSearchParams(location.search).get('display');
  const savedMode = prefs.get('clientMode', 'auto');
  selector.value = validModes.includes(queryMode) ? queryMode : validModes.includes(savedMode) ? savedMode : 'auto';
  // Freeze device detection before an on-screen keyboard can change dimensions.
  const coarse = matchMedia('(pointer: coarse)').matches;
  const width = innerWidth;
  let currentMode;
  // null for a session with no uid yet: no address names it.
  function terminalAddress(mode) {
    if (!s.uid) return null;
    return mode === 'mobile' ? `/mobile/${encodeURIComponent(NAME)}?uid=${s.uid}` : `/s/${s.uid}/`;
  }
  function selectClient() {
    const mode = resolveMode(selector.value, coarse, width);
    if (mode === currentMode) return;
    currentMode = mode;
    window.devboxCurrentMode = mode;
    window.dispatchEvent(new Event('devbox:display'));
    const client = mode === 'mobile' ? 'Driftty' : 'Standard terminal';
    document.getElementById('client-status').textContent = s.uid ? client : 'Terminal unavailable';
    ownTerminal.open(terminalAddress(mode));
  }
  reloadTerminal = ownTerminal.reload;
  selector.addEventListener('change', () => {
    prefs.set('clientMode', selector.value);
    const url = new URL(location.href);
    url.searchParams.delete('display');
    history.replaceState(null, '', url);
    selectClient();
  });
  selectClient();
  term.addEventListener('load', focusTerminal);
  const {title, description, cwd, color, work_item, prs, layout} = s;
  applyMeta({title, description, cwd, color, work_item, prs, layout});
  drawLinks(s);
  drawLifecycle(s);
  setInterval(refreshLifecycle, 15000);

  await startWidgets();
  mountBrowserPanel({api, term, focusTerminal});
  pollStatus();
  setInterval(pollStatus, 2000);
  watchForChildren();
})();
