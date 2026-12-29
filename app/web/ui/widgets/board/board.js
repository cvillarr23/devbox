// The work-manager board: efforts (PMs) in the user's priority order, each with its PM's card and
// status block, its workers and what it waits on, beside one decision list for the whole tree.
// Presentational: the PM workspace owns loading and writing, so the catalog renders every state
// from fixtures. board-model.js shapes the gateway's board for it.
import {html, cx} from '../../base/html.js';
import {Icon} from '../../base/icons.js';
import {Badge, Dot, Kind, PRBadge} from '../../base/badge.js';
import {Button, IconButton} from '../../base/button.js';
import {List, ListGroup, Row} from '../../containers/list.js';
import {Section} from '../../containers/section.js';
import {Progress} from '../../base/progress.js';
import {Seg} from '../../base/fields.js';
import {Empty, ErrorRetry, Loading} from '../../base/states.js';
import {NeedRow} from '../needs/needs.js';
import {cardModel} from '../../session/home-model.js';
import {get} from '../registry.js';
import {safeUrl} from '../../base/safe-url.js';
import {
  prProps,
  shownState,
  effortNeeds,
  workerSummary,
  statusLine,
  effortTitle,
  decisionRows,
  decisionCount,
  groupLabel,
} from './board-model.js';

const DOT = {waiting: 'waiting', working: 'accent', done: 'done'};
const STATE_TEXT = {waiting: 'waiting on you', working: 'working', idle: 'idle', done: 'done', ended: 'ended'};
const VIEWS = ['Board', 'Decide'];

// Each PR as the registered badge inside a link to it, with its review stage (changes requested,
// approved, ready to merge, checks failed) or failed checks named beside it: the badge shows only
// open, draft, merged or closed.
function Prs({prs}) {
  const PrBadge = get('pr-badge');
  return prs
    .map(prProps)
    .filter(Boolean)
    .map((pr) => {
      const badge = html`
        <${PrBadge} pr=${pr} />
      `;
      const href = safeUrl(pr.url);
      return html`
        <span class="dx-acts" key=${pr.repo + pr.n}>
          ${
            href
              ? html`
                  <a class="dx-plain" href=${href} target="_blank" rel="noopener noreferrer">${badge}</a>
                `
              : badge
          }
          ${
            pr.stage
              ? html`
                  <${Badge} tone=${pr.stage.tone}>${pr.stage.text}<//>
                `
              : pr.checks === 'fail' &&
                html`
                  <${Badge} tone="bad" icon="x">checks failed<//>
                `
          }
        </span>
      `;
    });
}

// One worker line: its state, progress, needs, blockers and PRs, with an Open button of its own.
// The row itself is not a control, so its PR links are never nested inside one.
function WorkerRow({worker, onOpen}) {
  const todo = worker.todo || {};
  const waiting = worker.needs_open + worker.prompts;
  const name = worker.title || worker.session;
  return html`
    <div class="dx-board-worker" data-depth=${Math.min(worker.depth, 3)}>
      <${Row}
        trail=${html`
          <${IconButton} icon="right" label=${'Open ' + name} onClick=${() => onOpen(worker.session)} />
        `}
        lead=${html`
          <${Dot} tone=${DOT[worker.state]} />
          <span class="dx-sr">${STATE_TEXT[shownState(worker.state)]}</span>
        `}
        title=${worker.title || worker.session}
        meta=${html`
          ${
            worker.title &&
            html`
              <span class="mono">${worker.session}</span>
            `
          }
          ${
            todo.total > 0 &&
            html`
              <${Progress} thin done=${todo.done} total=${todo.total} blocked=${worker.blockers} />
            `
          }
          ${
            waiting > 0 &&
            html`
              <${Badge} tone="waiting" icon="flag">
                ${waiting}
                <span class="dx-sr">${' '}waiting on you</span>
              <//>
            `
          }
          ${
            worker.blockers > 0 &&
            html`
              <${Badge} tone="bad" icon="alert">${worker.blockers} blocked<//>
            `
          }
          <${Prs} prs=${worker.prs} />
        `}
      />
    </div>
  `;
}

function Waits({dep}) {
  return html`
    <div class="dx-board-dep">
      <${Icon} n="alert" />
      <span>
        Waits on${' '}
        <b>${dep.title || dep.session}</b>
        ${dep.note && ': ' + dep.note}
      </span>
    </div>
  `;
}

// One effort: its heading (priority, move buttons), the PM's card, its status line, its workers
// (one summary line on a phone) and what it waits on.
export function Effort({effort, at, last, phone, disabled, onMove, onOpen}) {
  const SessionCard = get('session-card');
  const todo = effort.todo || {};
  const title = effortTitle(effort);
  const pm = {
    name: effort.session,
    title: effort.title || undefined,
    state: shownState(effort.state),
    needs: effortNeeds(effort) || undefined,
    todo: todo.total ? [todo.done, todo.total] : undefined,
    blocked: effort.blockers || undefined,
    prs: effort.prs.map(prProps).filter(Boolean),
    model: cardModel(effort.model),
  };
  const status = statusLine(effort.status);
  return html`
    <section class="dx-board-effort" aria-label=${title}>
      <div class="hd">
        <h3 class="tt">${title}</h3>
        <${Badge} tone=${at === 0 ? 'accent' : undefined}>P${effort.priority}<//>
        ${
          onMove &&
          html`
            <span class="mv">
              <${IconButton}
                icon="up"
                label=${'Move ' + title + ' up'}
                disabled=${disabled || at === 0}
                onClick=${() => onMove(at, -1)}
              />
              <${IconButton}
                icon="chev"
                label=${'Move ' + title + ' down'}
                disabled=${disabled || last}
                onClick=${() => onMove(at, 1)}
              />
            </span>
          `
        }
      </div>
      <${SessionCard}
        session=${pm}
        actions=${html`
          <${Button} size="sm" variant="ghost" icon="right" onClick=${() => onOpen(effort.session)}>Open<//>
        `}
      />
      ${
        status &&
        html`
          <p class="dx-board-status" title=${status}>
            <${Kind} k="state">status<//>
            ${' '}${status}
          </p>
        `
      }
      ${
        effort.workers.length > 0 &&
        (phone
          ? html`
              <div class="dx-section">
                <${Row}
                  title=${workerSummary(effort)}
                  lead=${html`
                    <${Icon} n="list" />
                  `}
                  onClick=${() => onOpen(effort.session)}
                />
              </div>
            `
          : html`
              <div class="dx-section">
                <${List}>
                  ${effort.workers.map(
                    (w) => html`
                      <${WorkerRow} key=${w.session} worker=${w} onOpen=${onOpen} />
                    `,
                  )}
                <//>
              </div>
            `)
      }
      ${effort.waits_on.map(
        (d) => html`
          <${Waits} key=${d.id} dep=${d} />
        `,
      )}
    </section>
  `;
}

function PromptRow({prompt, onOpen}) {
  const who = prompt.title || prompt.session;
  return html`
    <${Row}
      lead=${html`
        <${Icon} n="flag" />
      `}
      title=${who + ' · ' + (prompt.type || 'waiting') + ' prompt'}
      trail=${html`
        <${Button} size="sm" icon="right" aria-label=${'Open ' + who} onClick=${() => onOpen(prompt.session)}>Open<//>
      `}
    />
  `;
}

// The decide items and pending prompts, grouped by effort in priority order.
export function Decisions({board, now, busy, onTick, onOpen}) {
  const count = decisionCount(board);
  return html`
    <${Section}
      title="Decisions for you"
      heading=${3}
      badge=${
        count > 0 &&
        html`
          <${Badge} tone="waiting">${count}<//>
        `
      }
    >
      ${
        count === 0
          ? html`
              <${Empty} title="No decisions waiting on you." />
            `
          : html`
              <${List}>
                ${board.decisions.map(
                  (g) => html`
                    <${ListGroup} key=${g.session || '-'} label=${groupLabel(g, board)}>
                      ${decisionRows(g).map(
                        (row) => html`
                          <${NeedRow} key=${row.id} row=${row} source now=${now} disabled=${busy} onTick=${onTick} />
                        `,
                      )}
                      ${g.prompts.map(
                        (p) => html`
                          <${PromptRow} key=${p.session + '/' + p.id} prompt=${p} onOpen=${onOpen} />
                        `,
                      )}
                    <//>
                  `,
                )}
              <//>
            `
      }
    <//>
  `;
}

// The whole board. board: the `board` operation's result, or null while loading. view: Board or
// Decide (the phone shows one at a time). note: the last write's outcome, {text, error}; a failure is
// announced as an alert. onMove(at, dir),
// onTick(row, checked), onOpen(session), onView(view), onRetry(), and onChildren() for the phone's
// All children button (the board takes the Children tab's place there).
export function WorkBoard({
  board,
  error,
  note,
  busy = false,
  now,
  phone = false,
  view = 'Board',
  onView,
  onMove,
  onTick,
  onOpen,
  onRetry,
  onChildren,
}) {
  const children =
    phone &&
    onChildren &&
    html`
      <${Button} size="sm" variant="ghost" icon="list" onClick=${onChildren}>All children<//>
    `;
  if (!board) {
    return html`
      <div class=${cx('dx-board', phone && 'phone')}>
        ${
          children &&
          html`
            <div class="dx-board-head">${children}</div>
          `
        }
        ${
          error
            ? html`
                <${ErrorRetry} text=${error} onRetry=${onRetry} />
              `
            : html`
                <${Loading} rows=${4} />
              `
        }
      </div>
    `;
  }
  const count = decisionCount(board);
  const efforts =
    board.efforts.length === 0
      ? html`
          <${Empty} big title="No efforts yet" hint="Each child PM of this session shows here, in the order you set." />
        `
      : html`
          <div class="dx-board-efforts">
            ${board.efforts.map(
              (e, i) => html`
                <${Effort}
                  key=${e.session}
                  effort=${e}
                  at=${i}
                  last=${i === board.efforts.length - 1}
                  phone=${phone}
                  disabled=${busy}
                  onMove=${onMove}
                  onOpen=${onOpen}
                />
              `,
            )}
          </div>
        `;
  const decisions = html`
    <${Decisions} board=${board} now=${now} busy=${busy} onTick=${onTick} onOpen=${onOpen} />
  `;
  return html`
    <div class=${cx('dx-board', phone && 'phone')}>
      <div class="dx-board-head">
        <h2 class=${phone ? 'dx-sr' : 'tt'}>
          <${Icon} n="board" />
          ${' '}Board
        </h2>
        ${
          phone &&
          html`
            <${Seg}
              label="Show"
              options=${VIEWS.map((v) => (v === 'Decide' && count ? v + ' ' + count : v))}
              value=${view === 'Decide' && count ? 'Decide ' + count : view}
              onChange=${(v) => onView && onView(v.split(' ')[0])}
            />
          `
        }
        ${children}
      </div>
      ${
        note &&
        html`
          <div class="dx-needs-status" role=${note.error ? 'alert' : 'status'}>${note.text}</div>
        `
      }
      ${
        error &&
        html`
          <${ErrorRetry} text=${error} onRetry=${onRetry} />
        `
      }
      ${
        phone
          ? view === 'Decide'
            ? decisions
            : efforts
          : html`
              <div class="dx-board-cols">
                ${efforts}
                <div class="dx-board-side">${decisions}</div>
              </div>
            `
      }
    </div>
  `;
}
