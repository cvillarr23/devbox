// The PM workspace rail (the #398 rail mockup): rows for Needs me, the board, messages, the session
// tree and shells, grouped under section heads. Data comes in as props; the workspace maps its tree.
import {html, cx} from '../base/html.js';
import {Dot, Time} from '../base/badge.js';
import {Icon} from '../base/icons.js';
import {Progress} from '../base/progress.js';
import {IconButton} from '../base/button.js';
import {LEVEL_LABEL, levelTone} from '../session/attention-model.js';

const STATE_DOT = {waiting: 'waiting', working: 'accent', done: 'done'};
const STATE_TEXT = {
  waiting: 'needs you',
  working: 'working',
  idle: 'idle',
  done: 'done',
  ended: 'ended',
  unavailable: 'unavailable',
};

// A session's state as the lead dot, with the state in words for screen readers.
export function StateDot({state}) {
  return html`
    <${Dot} tone=${STATE_DOT[state]} pulse=${state === 'waiting'} />
    <span class="dx-sr">${STATE_TEXT[state] || state}</span>
  `;
}

// A session's attention level as the lead dot, named for screen readers.
export function LevelDot({level}) {
  return html`
    <${Dot} tone=${levelTone(level) || 'quiet'} pulse=${level === 'needs'} />
    <span class="dx-sr">${LEVEL_LABEL[level] || level}</span>
  `;
}

// A click on a link, a control or the ⋯ menu inside the row is that control's, not the row's. An <a>
// with no href (a work item without a URL) is a label, so a click on it selects the row.
const ownClick = (e) =>
  !!e.target.closest('a[href], select, input, textarea, .dx-rr-twist, .dx-rr-menu, button:not(.nm)');

// The fold control of a row with sessions below it.
function Twisty({open, count, onToggle}) {
  return html`
    <button
      type="button"
      class="dx-rr-twist"
      aria-expanded=${String(!!open)}
      aria-label=${open ? 'Collapse' : 'Expand ' + count + ' below'}
      title=${open ? 'Collapse' : 'Expand ' + count + ' below'}
      onClick=${onToggle}
    >
      <${Icon} n="right" />
    </button>
  `;
}

// One row: lead (dot or icon), title and time, then a meta line and an optional todo bar.
// The title is the row's button; the rest of the row forwards its clicks to it, so links and
// badges in the meta line stay their own controls. depth indents a row of the session tree;
// twisty: {open, count, onToggle} folds what is below it; menu is the row's ⋯ (SessionActions);
// count sits before the time (a badge); hint is the title's tooltip; detail goes under the meta line
// (the current row's lifecycle strip). onPointerDown is for a row that can be dragged.
// ring outlines a row that needs you.
// dots draws the row folded: the lead with its count over it, the title for screen readers and as the tooltip.
export function RailRow({
  lead,
  title,
  time,
  meta,
  todo,
  blocked,
  count,
  current,
  depth = 0,
  ended,
  twisty,
  menu,
  onClick,
  onPointerDown,
  label,
  hint,
  dots,
  detail,
  ring,
}) {
  if (dots)
    return html`
      <${DotRow}
        lead=${lead}
        title=${title}
        count=${count}
        current=${current}
        ended=${ended}
        onClick=${onClick}
        label=${label}
        hint=${hint}
      />
    `;
  const click = (e) => {
    if (onClick && !ownClick(e)) onClick(e);
  };
  return html`
    <div
      class=${cx('dx-rr', ended && 'ended', current && 'current', onClick && 'clickable', ring && 'ring')}
      style=${depth ? {'--depth': depth} : undefined}
      onClick=${click}
      onPointerDown=${onPointerDown}
    >
      <span class="tw">
        ${
          twisty &&
          html`
            <${Twisty} ...${twisty} />
          `
        }
      </span>
      <span class="lead">${lead}</span>
      ${
        onClick
          ? html`
              <button
                type="button"
                class="nm"
                aria-current=${current ? 'true' : undefined}
                aria-label=${label}
                title=${hint}
              >
                ${title}
              </button>
            `
          : html`
              <span class="nm" title=${hint}>${title}</span>
            `
      }
      <span class="end">
        ${count}${
          time &&
          html`
            <${Time} t=${time} />
          `
        }${
          menu &&
          html`
            <span class="dx-rr-menu">${menu}</span>
          `
        }
      </span>
      ${
        (meta || todo) &&
        html`
          <span class="sb">
            ${
              meta &&
              html`
                <span class="sbl">${meta}</span>
              `
            }${
              todo &&
              html`
                <${Progress} done=${todo[0]} total=${todo[1]} blocked=${blocked} thin />
              `
            }
          </span>
        `
      }
      ${
        detail &&
        html`
          <div class="dt">${detail}</div>
        `
      }
    </div>
  `;
}

function DotRow({lead, title, count, current, ended, onClick, label, hint}) {
  const name = label || (typeof title === 'string' ? title : undefined);
  return html`
    <button
      type="button"
      class=${cx('dx-rr', 'dots', ended && 'ended', current && 'current')}
      aria-current=${current ? 'true' : undefined}
      title=${hint || name}
      onClick=${onClick}
      disabled=${!onClick}
    >
      <span class="dx-sr">${name || title}</span>
      <span class="lead">${lead}</span>
      ${
        count &&
        html`
          <span class="ct">${count}</span>
        `
      }
    </button>
  `;
}

// A head over a run of rows: "Children · 4". folded makes it a disclosure that starts closed. dots
// draws it as a hairline over the run (folded or not), named for screen readers.
export function RailGroup({label, count, folded, dots, children}) {
  if (dots)
    return html`
      <div class="dx-rr-group dots" role="group" aria-label=${label}>${children}</div>
    `;
  const head = count === undefined ? label : label + ' · ' + count;
  if (folded)
    return html`
      <details class="dx-rr-group">
        <summary class="dx-rr-sec">${head}</summary>
        ${children}
      </details>
    `;
  return html`
    <div class="dx-rr-group" role="group" aria-label=${label}>
      <div class="dx-rr-sec" aria-hidden="true">${head}</div>
      ${children}
    </div>
  `;
}

// The rail's buttons and pickers under the rows (+ Shell, Adopt…, the merge policy).
export function RailActions({children}) {
  return html`
    <div class="dx-rr-actions">${children}</div>
  `;
}

// The rail's fold control, over its rows. folded: the rail shows dots, and the button opens it.
export function RailFold({folded, onToggle}) {
  const label = folded ? 'Expand rail' : 'Fold rail';
  return html`
    <div class=${cx('dx-rr-fold', folded && 'dots')}>
      <${IconButton}
        icon=${folded ? 'panelOpen' : 'panelClose'}
        label=${label}
        aria-expanded=${String(!folded)}
        onClick=${onToggle}
      />
    </div>
  `;
}
