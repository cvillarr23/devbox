import {useEffect, useRef, useState} from 'preact/hooks';
import {html, cx} from '../base/html.js';
import {IconButton} from '../base/button.js';
import {Icon} from '../base/icons.js';
import {Overlay, Sheet} from './overlay.js';

// Matches the density breakpoint in boot.js: at this width the menu opens as an action sheet.
const PHONE = '(max-width: 700px)';
const onPhone = () => typeof matchMedia === 'function' && matchMedia(PHONE).matches;

// Closes on a click outside ROOT while open. It listens in the capture phase, so a click on
// another menu's trigger (which stops its own event) still closes this one.
function useOutsideClick(open, root, close) {
  useEffect(() => {
    if (!open) return undefined;
    const onClick = (e) => {
      if (root.current && !root.current.contains(e.target)) close(false);
    };
    document.addEventListener('click', onClick, true);
    return () => document.removeEventListener('click', onClick, true);
  }, [open]);
}

const items = (root) => [...root.querySelectorAll('[role=menuitem]')];

// Arrow keys, Home and End move between items; Escape and Tab close. Escape is consumed, so a
// dialog around the menu stays open.
function onMenuKey(e, root, close, sheet) {
  const list = items(root);
  const at = list.indexOf(document.activeElement);
  const move = {ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: list.length - 1}[e.key];
  if (move !== undefined) {
    e.preventDefault();
    list[(move + list.length) % list.length].focus();
  } else if (e.key === 'Escape') {
    e.preventDefault();
    e.stopPropagation();
    close(true);
  } else if (e.key === 'Tab' && !sheet) {
    // the sheet is a modal: Overlay keeps Tab inside it
    close(false);
  }
}

function MenuItem({it, pick, sheet}) {
  if (it === '-')
    return html`
      <hr />
    `;
  return html`
    <button
      type="button"
      role="menuitem"
      tabindex=${sheet ? 0 : -1}
      class=${cx(it.danger && 'danger', it.suggested && 'suggested')}
      onClick=${(e) => {
        e.stopPropagation();
        pick(it.id);
      }}
    >
      ${
        it.icon &&
        html`
          <${Icon} n=${it.icon} />
        `
      }${it.label}${
        it.hint &&
        html`
          <span class="hint">${it.hint}</span>
        `
      }
    </button>
  `;
}

const menuItems = (list, pick, sheet) =>
  list.map(
    (it, i) => html`
      <${MenuItem} key=${it.id || i} it=${it} pick=${pick} sheet=${sheet} />
    `,
  );

// The phone's form of the open menu. A click on the scrim must not reach a row or card behind it.
function MenuSheet({title, list, pick, close}) {
  return html`
    <div onClick=${(e) => e.stopPropagation()}>
      <${Overlay} sheet onClose=${close}>
        <${Sheet} title=${title}>
          <div class="dx-menu inline" role="menu" aria-label=${title}>${menuItems(list, pick, true)}</div>
        <//>
      <//>
    </div>
  `;
}

// An overflow (⋯) menu for actions that shouldn't be one click away.
// items: [{id, label, icon?, hint?, danger?, suggested?} | '-']; suggested tints the entry the user is nudged toward; put destructive items last, after a '-'.
// Opening focuses the first item; closing with Escape or a pick returns focus to the trigger.
// On a phone the open menu is a bottom action sheet titled SHEETTITLE (default LABEL).
export function Menu({items: list, label = 'More actions', sheetTitle, onPick, defaultOpen = false}) {
  const [open, setOpen] = useState(defaultOpen);
  const root = useRef(null);
  const trigger = () => root.current && root.current.querySelector('.dx-ibtn');
  const close = (refocus) => {
    setOpen(false);
    if (refocus && trigger()) trigger().focus();
  };
  useOutsideClick(open, root, close);
  useEffect(() => {
    if (open && !defaultOpen && root.current) {
      const first = items(root.current)[0];
      if (first) first.focus();
    }
  }, [open]);
  const pick = (id) => {
    close(true);
    if (onPick) onPick(id);
  };
  return html`
    <span class="dx-menuwrap" ref=${root} onKeyDown=${(e) => open && onMenuKey(e, root.current, close, onPhone())}>
      <${IconButton}
        icon="dots"
        label=${label}
        aria-haspopup="menu"
        aria-expanded=${String(open)}
        onClick=${(e) => {
          e.stopPropagation();
          setOpen(!open);
        }}
      />
      ${
        open &&
        (onPhone()
          ? html`
              <${MenuSheet} title=${sheetTitle || label} list=${list} pick=${pick} close=${() => close(true)} />
            `
          : html`
              <div class="dx-menu" role="menu" aria-label=${label}>${menuItems(list, pick)}</div>
            `)
      }
    </span>
  `;
}
