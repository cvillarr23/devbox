import * as N from '../ui/widgets/needs/needs-panel.js';
import * as B from '../ui/widgets/board/board-panel.js';
import {M, ws, isPhone} from './state.js';
import {select, renderTabs} from './index.js';
import {renderRail} from './rail.js';

// --- the work-manager board: read again whenever the tree stream moves what it shows ---------
// boardSig: the tree signature the shown board was read at; triedSig: the last one a read was tried at,
// so a failed read is retried on a real change or Retry, not on every tree patch.
let board = null,
  boardSig = '',
  triedSig = '',
  boardLoading = false,
  boardAgain = false,
  boardTicket = 0;
let boardBusy = false,
  boardNote = null,
  boardError = '',
  boardView = 'Board';

export function renderBoard() {
  if (boardVisible()) drawBoard();
  loadBoard();
}

// The board is on screen: its mode, and neither the shared browser nor the phone's Widgets tab over it.
const boardVisible = () =>
  ws.mode === 'board' &&
  !(ws.ctx.panel && !ws.ctx.panel.hidden) &&
  !document.body.classList.contains('sv-widgets') &&
  !railCovers();
// On a phone the children rail (All children) covers the board.
const railCovers = () => isPhone() && document.body.classList.contains('ws-open');
// The covered board takes no focus and shows nothing running; once the rail closes it reads again.
export function syncBoardCover() {
  const covered = railCovers();
  if (ws.boardBox.inert === covered) return;
  ws.boardBox.inert = covered;
  if (ws.mode !== 'board') return;
  if (covered) B.clearBoard(ws.boardBox);
  else renderBoard();
}
// The Board rail row's count: the decisions waiting, or nothing while the board shown is stale.
export const boardDecisions = () =>
  boardSig === B.signature(ws.state.nodes, ws.state.root) ? B.decisionCount(board) : 0;
const boardStale = () => !B.boardIsCurrent(boardSig, B.signature(ws.state.nodes, ws.state.root));

// One read at a time, through the `board` operation; a stream change or a write during it asks for
// one more. The ticket drops a response that a later read has superseded.
async function loadBoard() {
  if (!boardVisible()) return;
  const sig = B.signature(ws.state.nodes, ws.state.root);
  if (sig === triedSig && !boardAgain) return;
  if (boardLoading) {
    boardAgain = true;
    return;
  }
  triedSig = sig;
  boardLoading = true;
  boardAgain = false;
  const ticket = ++boardTicket;
  try {
    const r = await fetch('/api/sessions/' + encodeURIComponent(ws.ctx.pm) + '/board', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: '{}',
    });
    const data = await r.json().catch(() => null);
    if (!r.ok) throw new Error((data && data.error) || 'HTTP ' + r.status);
    if (!B.isBoard(data)) throw new Error('an unreadable response');
    if (ticket === boardTicket) {
      board = data;
      boardSig = sig;
      boardError = '';
    }
  } catch (e) {
    if (ticket === boardTicket) boardError = 'Could not load the board (' + ((e && e.message) || e) + ').';
  } finally {
    boardLoading = false;
  }
  // The tree moved on during the read (even back to an earlier state): read once more for where it is now.
  if (!boardError && B.signature(ws.state.nodes, ws.state.root) !== sig) boardAgain = true;
  if (boardVisible()) drawBoard();
  renderRail(); // the Board row's decision count
  renderTabs();
  if (boardAgain && boardVisible()) loadBoard();
}

function drawBoard() {
  const phone = isPhone();
  B.renderBoard(ws.boardBox, {
    board,
    error: boardError,
    note: boardNote,
    busy: boardBusy || boardStale(),
    now: Date.now() / 1000,
    phone,
    view: boardView,
    onView: (v) => {
      boardView = v;
      drawBoard();
    },
    onMove: moveEffort,
    onTick: tickDecision,
    onOpen: openSession,
    onRetry: () => {
      if (boardVisible()) {
        boardAgain = true;
        loadBoard();
      }
    },
    onChildren: phone
      ? () => {
          document.body.classList.add('ws-open');
          renderTabs();
        }
      : null,
  });
}

// A session the workspace streams opens in place; one deeper than the stream (a prompt far down the
// tree) opens its own page.
function openSession(name) {
  if (name === ws.state.root)
    select(null); // the work manager's own prompt: its terminal, already here
  else if (M.selectable(ws.state, name)) select(name);
  else location.href = '/view/' + encodeURIComponent(name);
}

// Swap an effort with its neighbour: the whole order, written against the rev the board was read at.
// An effort without a uid (ending) can't be named in the write: read the board again instead.
function moveEffort(at, dir) {
  const names = board && B.moved(board, at, dir);
  if (!names) return;
  const unnamed = B.unnamed(board);
  if (unnamed.length) {
    boardNote = {
      text:
        'Not saved: ' +
        unnamed.join(', ') +
        " is ending, so the order can't name it. The board was reloaded: try again.",
      error: true,
    };
    boardAgain = true;
    loadBoard();
    return;
  }
  writeBoard(async () => {
    const r = await fetch('/api/sessions/' + encodeURIComponent(ws.ctx.pm) + '/widgets/board', {
      method: 'PUT',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({items: B.orderItems(board, names), base_rev: board.rev}),
    });
    if (r.status === 409)
      return {
        text: 'The board changed meanwhile, so the order was not saved. It was reloaded: try again.',
        error: true,
      };
    if (!r.ok)
      return {text: 'Not saved: ' + ((await r.json().catch(() => ({}))).error || 'HTTP ' + r.status), error: true};
    return {text: 'Order saved.'};
  });
}

// A row may hold items of several sessions, written one session at a time: a failure part way names
// the sessions already written and the one that failed.
function tickDecision(row, checked) {
  writeBoard(async () => {
    const written = [];
    for (const [session, ops] of Object.entries(N.stateOps(row.items, checked ? 'done' : 'open'))) {
      const failed = await N.apply(Object.fromEntries([[session, ops]]));
      if (failed)
        return {
          text: B.partialNote(written, session, (failed.data && failed.data.error) || failed.status, failed.status),
          error: true,
        };
      written.push(session);
    }
    return {text: checked ? 'Done. The agents that asked were told.' : 'Reopened.'};
  });
}

// Run WRITE (which resolves to the note to show, {text, error}), then read the board again whatever happened, so a
// refused or failed write shows the real state and the controls come back.
async function writeBoard(write) {
  if (boardBusy) return;
  boardBusy = true;
  drawBoard();
  try {
    boardNote = await write();
  } catch (e) {
    boardNote = {text: 'Not saved: could not reach devbox (' + ((e && e.message) || e) + ').', error: true};
  }
  boardBusy = false;
  boardAgain = true;
  await loadBoard();
  if (boardVisible()) drawBoard();
}
