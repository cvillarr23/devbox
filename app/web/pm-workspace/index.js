// The PM workspace: a rail of child sessions with live status, and a main-area pane for the
// selected child. Everything an agent wrote is set with textContent; plans go through
// parseMarkdown in ui/base/markdown-model.js, which keeps no raw HTML.
import * as N from '../ui/widgets/needs/needs-panel.js';
import * as B from '../ui/widgets/board/board-panel.js';
import {watchRequests} from '../ui/session/membership.js';
import {M, ws, cardsOn, hideKey} from './state.js';
import {html, render as renderUi, TabBar} from 'devbox/ui';
import {el} from './dom.js';
import {renderRail} from './rail.js';
import {renderChild, renderShell, renderForm, initShell} from './child.js';
import {renderQueue} from './needs.js';
import {renderBoard, syncBoardCover} from './board.js';
import {renderMessages, stopMessagePoll} from './messages.js';
import {initFrames, syncFrames} from './frames.js';
import {switchTimer, watchTree} from '../ui/app/perf-telemetry.js';

let stream = null;

window.devboxWorkspace = {
  // Open the Messages view on one child's thread (null: the first thread with unread messages).
  openMessages(child) {
    showMessages(child);
  },
  start,
  select,
};

function start(options) {
  ws.ctx = options;
  ws.leases = ws.ctx.leases;
  ws.typingHolder = ws.leases.holder;
  ws.leases.onChange = () => rerender(); // the typing chip and the cards' typing lock
  ws.rail = ws.ctx.rail;
  ws.pane = ws.ctx.pane;
  ws.term = ws.ctx.term;
  const q = new URLSearchParams(location.search);
  ws.selected = q.get('child') || null;
  ws.focusPrompt = q.get('prompt') || null; // a push link: scroll to and mark this card once
  ws.mode = ws.selected ? 'child' : 'pm';
  buildPane();
  addEventListener('devbox:display', () => {
    rerender();
    syncFrames();
  });
  addEventListener('devbox:layout', () => rerender()); // the rail folds to dots, opens over the terminal or unfolds
  // The phone's children list is phone-only. Maximize follows the window's own resize listener; no
  // rerender here, which would discard an unsent message in the composer.
  matchMedia('(max-width:700px)').addEventListener('change', () => {
    document.body.classList.remove('ws-open');
    if (ws.state) renderTabs(); // the Children tab's highlight follows ws-open
    if (ws.state && ws.mode === 'board') renderBoard(); // the layout changes, and a read missed while covered starts
  });
  watchRequests(ws.ctx.pm, ws.rail);
  connect();
  // The shared browser is a main-area view: its panel opening or closing re-renders the workspace.
  new MutationObserver(() => {
    if (!ws.ctx.panel.hidden) {
      document.body.classList.remove('sv-widgets');
      ws.term.inert = false;
    }
    if (!ws.ctx.panel.hidden && ws.state) ws.seenOpen = M.lastRemoteOpen(ws.state);
    syncFrames();
    rerender();
  }).observe(ws.ctx.panel, {attributes: true, attributeFilter: ['hidden']});
  addEventListener('popstate', () => {
    const c = new URLSearchParams(location.search).get('child');
    select(c, false);
  });
}

// --- stream --------------------------------------------------------------
function connect() {
  if (stream) stream.close();
  stream = new EventSource(
    '/api/sessions/' + encodeURIComponent(ws.ctx.pm) + '/tree/events?depth=' + (ws.ctx.depth || 3),
  );
  for (const kind of ['snapshot', 'patch']) {
    stream.addEventListener(kind, (e) => {
      try {
        ws.state = M.reduce(ws.state, kind, JSON.parse(e.data));
      } catch (err) {
        console.error(err);
        return;
      }
      if (kind === 'snapshot' && !ws.seenOpen) ws.seenOpen = M.lastRemoteOpen(ws.state); // pages opened before this one don't count
      syncFrames(); // a ?child= selection made before the first snapshot starts its terminal here
      rerender();
    });
  }
  watchTree(stream, ws.ctx.pm);
  // EventSource reconnects by itself; the server answers each connection with a fresh snapshot.
}

let queued = false;
export function rerender() {
  if (queued || !ws.state) return;
  queued = true;
  requestAnimationFrame(() => {
    queued = false;
    render();
    syncFrames();
  });
}

// --- selection -----------------------------------------------------------
export function setUrl(child) {
  const url = new URL(location.href);
  if (child) url.searchParams.set('child', child);
  else url.searchParams.delete('child');
  url.searchParams.delete('from');
  history.replaceState(null, '', url);
}

export function select(child, remember = true) {
  if (ws.ctx.panel && !ws.ctx.panel.hidden) ws.ctx.hideBrowser();
  if (child && child !== ws.selected) switchTimer.start(child);
  else if (!child) switchTimer.cancel();
  ws.selected = child;
  ws.mode = child ? 'child' : 'pm';
  if (remember) setUrl(child);
  ws.ctx.onMode && ws.ctx.onMode(ws.mode);
  render();
  syncFrames();
}
export function showQueue() {
  if (ws.ctx.panel && !ws.ctx.panel.hidden) ws.ctx.hideBrowser();
  ws.selected = null;
  ws.mode = 'prompts';
  setUrl(null);
  ws.ctx.onMode && ws.ctx.onMode(ws.mode);
  render();
  syncFrames();
}

export function showBoard() {
  if (ws.ctx.panel && !ws.ctx.panel.hidden) ws.ctx.hideBrowser();
  ws.selected = null;
  ws.mode = 'board';
  setUrl(null);
  ws.ctx.onMode && ws.ctx.onMode(ws.mode);
  render();
  syncFrames();
}

// The Graph view: this PM's subtree on the graph page, embedded. The frame exists only while the view
// shows, so leaving it closes the graph's event stream.
export function showGraph() {
  if (ws.ctx.panel && !ws.ctx.panel.hidden) ws.ctx.hideBrowser();
  ws.selected = null;
  ws.mode = 'graph';
  setUrl(null);
  ws.ctx.onMode && ws.ctx.onMode(ws.mode);
  render();
  syncFrames();
}

function renderGraph() {
  if (ws.graphBox.firstChild) return;
  const frame = document.createElement('iframe');
  frame.title = 'Graph of ' + ws.ctx.pm;
  frame.className = 'ws-graph-frame';
  frame.src = '/graph?' + new URLSearchParams({root: ws.ctx.pm, embed: '1'});
  ws.graphBox.append(frame);
}

export function showMessages(child) {
  if (!ws.state) return;
  if (ws.ctx.panel && !ws.ctx.panel.hidden) ws.ctx.hideBrowser();
  ws.selected = null;
  ws.mode = 'messages';
  ws.msgThread = child || null;
  setUrl(null);
  ws.ctx.onMode && ws.ctx.onMode(ws.mode);
  render();
  syncFrames();
}

// --- rendering -----------------------------------------------------------
export function render() {
  if (!ws.state) return;
  if (ws.selected && !M.selectable(ws.state, ws.selected)) {
    // The child ended (or never existed): fall back to the PM.
    ws.selected = null;
    if (ws.mode === 'child') {
      ws.mode = 'pm';
      setUrl(null);
      ws.ctx.onMode && ws.ctx.onMode(ws.mode);
      syncFrames();
    }
  }
  renderRail();
  renderTabs();
  const browserOpen = !!ws.ctx.panel && !ws.ctx.panel.hidden;
  if (browserOpen) B.clearBoard(ws.boardBox); // nothing in a covered board (a retry countdown) keeps running
  ws.pane.hidden = ws.mode === 'pm' || browserOpen;
  ws.term.hidden = ws.mode !== 'pm' || browserOpen;
  if (browserOpen) return;
  const shell = ws.mode === 'child' && ws.state.nodes[ws.selected] && ws.state.nodes[ws.selected].kind === 'shell';
  sections({
    head: ws.mode === 'child' && !shell,
    cards: ws.mode === 'child' && !shell,
    links: ws.mode === 'child' && !shell,
    term: ws.mode === 'child' && !shell,
    queue: ws.mode === 'prompts',
    board: ws.mode === 'board',
    messages: ws.mode === 'messages',
    graph: ws.mode === 'graph',
    shell,
    form: ws.mode === 'new',
  });
  if (shell) renderShell();
  else if (ws.mode === 'child') renderChild();
  else if (ws.mode === 'prompts') renderQueue();
  else if (ws.mode === 'board') renderBoard();
  else if (ws.mode === 'messages') renderMessages();
  else if (ws.mode === 'graph') renderGraph();
  else if (ws.mode === 'new') renderForm();
}

// The phone's bottom tab bar: Needs me (prompts and items), Children (the rail as a full-width list), Graph
// (this PM's subtree) and the PM's own terminal.
export function renderTabs() {
  const bar = ws.ctx.tabs;
  if (!bar) return;
  const unread = M.messageThreads(ws.state).reduce((sum, t) => sum + t.unread, 0);
  const count = M.promptCount(ws.state.nodes, ws.state.root) + N.treeCount(ws.state.nodes, ws.state.root);
  const widgets = document.body.classList.contains('sv-widgets');
  ws.term.inert = widgets;
  syncBoardCover();
  const manager = B.hasBoard(ws.state.nodes, ws.state.root);
  let active = widgets ? 'widgets' : M.activeTab(ws.mode, document.body.classList.contains('ws-open'));
  if (manager && active === 'children') active = 'board'; // a work manager's Board tab stands in for Children
  const leaveWidgets = () => {
    document.body.classList.remove('sv-widgets');
    ws.term.inert = false;
  };
  const leave = (fn) => () => {
    leaveWidgets();
    fn();
  };
  const tabs = [
    {id: 'prompts', label: 'Needs me', icon: 'flag', count, run: leave(showQueue)},
    manager
      ? {
          id: 'board',
          label: 'Board',
          icon: 'board',
          count: unread,
          tone: 'accent',
          run: () => {
            leaveWidgets();
            document.body.classList.remove('ws-open');
            showBoard();
          },
        }
      : {
          id: 'children',
          label: 'Children',
          icon: 'list',
          count: unread,
          tone: 'accent',
          run: () => {
            leaveWidgets();
            document.body.classList.toggle('ws-open', !(document.body.classList.contains('ws-open') && !widgets));
          },
        },
    {id: 'graph', label: 'Graph', icon: 'graph', run: leave(showGraph)},
    {id: 'terminal', label: 'Terminal', icon: 'terminal', run: leave(() => select(null))},
    {
      id: 'widgets',
      label: 'Widgets',
      icon: 'sliders',
      count: window.devboxNeedsOpen || 0,
      run: () => document.body.classList.add('sv-widgets'),
    },
  ];
  const pick = (id) => {
    tabs.find((t) => t.id === id).run();
    renderTabs();
  };
  renderUi(
    html`
      <${TabBar} tabs=${tabs} active=${active} onPick=${pick} />
    `,
    bar,
  );
  if (ws.mode === 'board' && widgets) B.clearBoard(ws.boardBox); // the Widgets tab covers the board
}

for (const type of ['devbox:needs-count', 'devbox:phone-tab'])
  addEventListener(type, () => {
    if (ws.ctx && ws.state) renderTabs();
  });

function sections(show) {
  ws.header.hidden = !show.head;
  ws.cards.hidden = !show.cards || !cardsOn();
  ws.linksBox.hidden = !show.links;
  ws.termBox.hidden = !show.term || (!!ws.ctx.prefs.get(hideKey(), false) && cardsOn());
  ws.queue.hidden = !show.queue;
  ws.msgBox.hidden = !show.messages;
  ws.boardBox.hidden = !show.board;
  if (!show.board) B.clearBoard(ws.boardBox);
  if (!show.messages) stopMessagePoll();
  ws.graphBox.hidden = !show.graph;
  if (!show.graph) ws.graphBox.replaceChildren(); // the graph's stream and timers end with its frame
  ws.shellBox.hidden = !show.shell;
  ws.formBox.hidden = !show.form;
}

// --- child pane ----------------------------------------------------------
function buildPane() {
  ws.header = el('div', undefined, 'ws-head');
  ws.cards = el('div', undefined, 'ws-cards');
  ws.queue = el('div', undefined, 'ws-queue');
  ws.promptBox = el('div', undefined, 'ws-prompts');
  ws.needsBox = el('div', undefined, 'dx-section');
  ws.queue.append(ws.promptBox, ws.needsBox);
  ws.msgBox = el('div', undefined, 'ws-messages');
  ws.boardBox = el('div', undefined, 'ws-board');
  ws.graphBox = el('div', undefined, 'ws-graph');
  ws.termBox = el('div', undefined, 'ws-term');
  ws.frameNote = el('div', '', 'muted ws-note');
  ws.frameSlot = el('div', undefined, 'ws-frame-slot'); // where the selected child's frame is laid over
  ws.termBox.append(ws.frameNote, ws.frameSlot);
  initFrames();
  ws.linksBox = el('div', undefined, 'ws-links');
  ws.shellBox = el('div', undefined, 'ws-shell');
  ws.shellTitle = el('div', undefined, 'ws-title');
  ws.shellFrame = document.createElement('iframe');
  ws.shellFrame.title = 'Shell';
  ws.shellFrame.className = 'ws-frame';
  ws.shellFrame.allow = 'clipboard-read; clipboard-write';
  ws.shellBox.append(ws.shellTitle, ws.shellFrame);
  initShell();
  ws.formBox = el('div', undefined, 'ws-form');
  ws.pane.append(
    ws.header,
    ws.linksBox,
    ws.cards,
    ws.queue,
    ws.boardBox,
    ws.graphBox,
    ws.msgBox,
    ws.termBox,
    ws.shellBox,
    ws.formBox,
  );
}
