// A splitter between two panes, vertical unless orientation says horizontal: drag it, or focus it and use the arrow keys, Home and End.
// Double-click resets. The drag captures the pointer, so a terminal iframe under it never swallows the
// moves, and body.resizing lets the page turn pointer events off on its frames while it lasts.
import {h, render} from 'preact';
import {html, cx} from '../base/html.js';

// label: the accessible name ("Resize widgets"); controls: the id of the pane it sizes; value, min,
// max: its width in px. onDrag(clientX, or clientY when horizontal) while dragging; onCommit('drag' | 'key') once a drag ends or a
// key moved it; onKey(key) → true when the key was handled; onReset() on double-click.
export function Splitter(props) {
  const {label, controls, value, min, max, onDrag, onCommit, onKey, onReset, dragging} = props;
  const {orientation = 'vertical'} = props;
  const down = (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    e.currentTarget.setPointerCapture(e.pointerId);
    e.currentTarget.classList.add('dragging');
    document.body.classList.add('resizing');
  };
  const move = (e) => {
    if (e.currentTarget.hasPointerCapture(e.pointerId) && onDrag)
      onDrag(orientation === 'horizontal' ? e.clientY : e.clientX);
  };
  const end = (e) => {
    e.currentTarget.classList.remove('dragging');
    document.body.classList.remove('resizing');
    if (onCommit) onCommit('drag');
  };
  const key = (e) => {
    if (onKey && onKey(e.key)) {
      e.preventDefault();
      if (onCommit) onCommit('key');
    }
  };
  return html`
    <div
      class=${cx('dx-splitter', dragging && 'dragging')}
      role="separator"
      aria-orientation=${orientation}
      aria-label=${label}
      aria-controls=${controls}
      aria-valuenow=${Math.round(value)}
      aria-valuemin=${min}
      aria-valuemax=${max}
      tabindex="0"
      title=${label}
      onPointerDown=${down}
      onPointerMove=${move}
      onLostPointerCapture=${end}
      onKeyDown=${key}
      onDblClick=${onReset}
    ></div>
  `;
}

// For classic scripts (the session page): draw a Splitter into EL, and again with new props.
export function mount(el, props) {
  render(h(Splitter, props), el);
}
