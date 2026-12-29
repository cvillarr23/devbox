// A list the user reorders by dragging a row's handle, with a mouse or a finger, or with the arrow keys
// on the handle. Only the handle takes the drag (touch-action: none), so the page still scrolls under
// the rest of the row. The list never reorders itself: onMove(from, to) asks the owner, which saves and
// passes the new items back.
import {useEffect, useRef, useState} from 'preact/hooks';
import {html, cx} from '../base/html.js';
import {Icon} from '../base/icons.js';
import {IconButton} from '../base/button.js';

// Where a row dragged from FROM lands with the pointer at Y, given the vertical middle of every row
// as laid out when the drag began: past each other row whose middle the pointer has crossed.
export function dropIndex(mids, y, from) {
  let to = from;
  mids.forEach((mid, i) => {
    if (i < from && y < mid) to = Math.min(to, i);
    if (i > from && y > mid) to = Math.max(to, i);
  });
  return to;
}

// ITEMS with the one at FROM moved to TO, for showing a drag before it is dropped.
export const preview = (items, from, to) => {
  const next = items.slice();
  next.splice(to, 0, next.splice(from, 1)[0]);
  return next;
};

const middles = (list) =>
  [...list.children].map((row) => {
    const r = row.getBoundingClientRect();
    return r.top + r.height / 2;
  });

// items: [{id, name}]; render(item) draws the rest of a row. label names the list for screen readers,
// and must differ between two lists on one page.
// arrows adds up and down buttons beside the handle (hidden on a phone, where the row needs the width).
export function SortableList({items, render, onMove, label, arrows = true}) {
  const list = useRef(null);
  const how =
    'dx-sort-' +
    String(label)
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-') +
    '-how';
  const [drag, setDrag] = useState(null); // {from, to, mids, id}
  const [said, setSaid] = useState('');
  // The row moved from the keyboard: its handle keeps focus as the rows reorder under it.
  const follow = useRef(null);
  useEffect(() => {
    if (!follow.current || !list.current) return;
    const grip = list.current.querySelector(`li[data-id="${CSS.escape(follow.current)}"] .grip`);
    if (grip && document.activeElement !== grip) grip.focus();
  });
  const move = (from, to) => {
    if (to < 0 || to >= items.length || to === from) return;
    onMove(from, to);
    setSaid(`${items[from].name} moved to position ${to + 1} of ${items.length}`);
  };
  const keys = (i) => (e) => {
    const to = {ArrowUp: i - 1, ArrowDown: i + 1, Home: 0, End: items.length - 1}[e.key];
    if (to === undefined) return;
    e.preventDefault();
    follow.current = items[i].id;
    move(i, to);
  };
  const down = (i) => (e) => {
    if (e.button > 0) return;
    follow.current = null;
    e.currentTarget.setPointerCapture(e.pointerId);
    setDrag({from: i, to: i, mids: middles(list.current), id: items[i].id});
  };
  const over = (e) => {
    if (drag) setDrag({...drag, to: dropIndex(drag.mids, e.clientY, drag.from)});
  };
  const up = () => {
    if (drag) {
      setDrag(null);
      move(drag.from, drag.to);
    }
  };
  const shown = drag ? preview(items, drag.from, drag.to) : items;
  return html`
    <div class="dx-sortable">
      <ol ref=${list} class=${cx(!arrows && 'noarrows')} aria-label=${label}>
        ${shown.map((item) => {
          const i = items.indexOf(item);
          return html`
            <li key=${item.id} data-id=${item.id} class=${cx(drag && drag.id === item.id && 'dragging')}>
              <button
                type="button"
                class="grip"
                aria-label=${`Move ${item.name}, position ${i + 1} of ${items.length}`}
                aria-describedby=${how}
                onKeyDown=${keys(i)}
                onPointerDown=${down(i)}
                onPointerMove=${over}
                onPointerUp=${up}
                onPointerCancel=${() => setDrag(null)}
              >
                <${Icon} n="dots" />
              </button>
              ${
                arrows &&
                html`
                  <span class="arrows">
                    <${IconButton}
                      icon="up"
                      label=${'Move ' + item.name + ' up'}
                      disabled=${i === 0}
                      onClick=${() => move(i, i - 1)}
                    />
                    <${IconButton}
                      icon="chev"
                      label=${'Move ' + item.name + ' down'}
                      disabled=${i === items.length - 1}
                      onClick=${() => move(i, i + 1)}
                    />
                  </span>
                `
              }
              <div class="body">${render(item)}</div>
            </li>
          `;
        })}
      </ol>
      <span id=${how} class="dx-sr">Drag, or use the up and down arrow keys, to reorder.</span>
      <span class="dx-sr" role="status">${said}</span>
    </div>
  `;
}
