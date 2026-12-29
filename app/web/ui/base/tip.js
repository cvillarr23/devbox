import {cloneElement, toChildArray} from 'preact';
import {useId, useState} from 'preact/hooks';
import {html, cx} from './html.js';

// An instant tooltip: TEXT shows straight away on hover, focus or tap (a tap focuses the trigger), in
// place of the browser's slow native `title`. By default the wrapper is the focusable trigger, named by
// LABEL (TEXT when there is none) with ROLE (img by default, as for a track segment). Pass `control`
// when the one child is already a link or button: that child stays the trigger and gets
// aria-describedby. SIDE is top (default) or bottom; ALIGN is center (default), or start or end for a
// trigger at the left or right edge, so the bubble stays on screen.
export function Tip({text, children, label, control, role = 'img', side = 'top', align, class: extra}) {
  const id = useId();
  const bubble = html`
    <span class="bubble" role="tooltip" id=${id}>${text}</span>
  `;
  if (control) {
    const [child] = toChildArray(children);
    return html`
      <span class=${cx('dx-tip', side, align, extra)}>${cloneElement(child, {'aria-describedby': id})}${bubble}</span>
    `;
  }
  const [open, setOpen] = useState(false);
  const described = label && label !== text ? id : undefined;
  // A tap toggles it too, for a touch browser that doesn't focus a span on tap.
  return html`
    <span
      class=${cx('dx-tip', 'trigger', side, align, open && 'open', extra)}
      tabindex="0"
      onClick=${() => setOpen(!open)}
      onBlur=${() => setOpen(false)}
      role=${role}
      aria-label=${label || text}
      aria-describedby=${described}
    >
      ${children}${bubble}
    </span>
  `;
}
