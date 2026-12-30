// Dragging a pane or a session with the pointer. HTML's own drag and drop isn't used: the web view's handling
// of dropped files can swallow it.
import {areaOf, zoneOf} from './drop-model.js';

/** How far the pointer goes before a press is a drag and not a click. */
const THRESHOLD = 5; // px

const passed = (from, {clientX, clientY}) => Math.hypot(clientX - from.x, clientY - from.y) >= THRESHOLD;

/** A press on a control of its own inside what can be dragged stays that control's. */
const onControl = (target) => !!target.closest('button:not(.nm), a[href], input, select, textarea, .dx-rr-menu');

/** What is under the pointer that takes a drop, with the box to mark, or null. */
function targetAt(x, y) {
  const under = document.elementFromPoint(x, y)?.closest('[data-drop-pane], [data-drop-tab]');
  if (!under) return null;
  const box = under.getBoundingClientRect();
  if (under.dataset.dropTab) return {target: {kind: 'tab', tabId: under.dataset.dropTab}, area: box};
  const zone = zoneOf(box, x, y);
  return {target: {kind: 'pane', paneId: under.dataset.dropPane, zone}, area: areaOf(box, zone)};
}

/** The label at the pointer and the mark over the place it would land. */
function preview(label) {
  const make = (name) => document.body.appendChild(Object.assign(document.createElement('div'), {className: name}));
  const mark = make('drop-mark');
  const name = make('drag-label');
  name.textContent = label;
  document.body.classList.add('dragging');
  return {
    move({clientX, clientY}, found) {
      Object.assign(name.style, {left: `${clientX + 12}px`, top: `${clientY + 12}px`});
      mark.hidden = !found;
      if (!found) return;
      const {left, top, width, height} = found.area;
      Object.assign(mark.style, {left: `${left}px`, top: `${top}px`, width: `${width}px`, height: `${height}px`});
    },
    remove() {
      mark.remove();
      name.remove();
      document.body.classList.remove('dragging');
    },
  };
}

/** The release that ends a drag must not also count as a click on what was dragged. */
function swallowClick() {
  const swallow = (event) => event.stopPropagation();
  window.addEventListener('click', swallow, {capture: true, once: true});
  setTimeout(() => window.removeEventListener('click', swallow, true));
}

/**
 * Call from a pointerdown. It becomes a drag once the pointer has moved; Escape gives it up. ONDROP gets the
 * target that `applyDrop` takes.
 */
export function startDrag(event, label, onDrop) {
  if (event.button !== 0 || onControl(event.target)) return;
  const from = {x: event.clientX, y: event.clientY};
  let shown = null;
  let found = null;

  const move = (next) => {
    if (!shown && !passed(from, next)) return;
    shown ??= preview(label);
    found = targetAt(next.clientX, next.clientY);
    shown.move(next, found);
  };
  const end = (drop) => {
    for (const [type, listener] of listeners) window.removeEventListener(type, listener, true);
    if (!shown) return;
    shown.remove();
    swallowClick();
    if (drop && found) onDrop(found.target);
  };
  const escape = (key) => {
    if (key.key !== 'Escape' || !shown) return;
    key.preventDefault();
    key.stopPropagation();
    end(false);
  };
  const listeners = [
    ['pointermove', move],
    ['pointerup', () => end(true)],
    ['pointercancel', () => end(false)],
    ['blur', (blurred) => blurred.target === window && end(false)],
    ['keydown', escape],
  ];
  for (const [type, listener] of listeners) window.addEventListener(type, listener, true);
}
