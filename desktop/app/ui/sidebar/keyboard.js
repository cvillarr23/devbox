// What the sidebar's keys do to the page.
import {useEffect, useLayoutEffect, useRef} from 'devbox/ui';
import {folds, rowAfter, shortcutOf} from './keys.js';

const isMac = navigator.platform.startsWith('Mac');

const rowButtons = (sidebar) => [...sidebar.querySelectorAll('.dx-rr .nm')];

function moveTo(event, button) {
  const buttons = rowButtons(button.closest('nav'));
  const to = rowAfter(event.key, buttons.indexOf(button), buttons.length);
  if (to === null) return;
  event.preventDefault(); // or the sidebar would scroll as well
  buttons[to].focus();
}

function fold(event, button) {
  const twisty = button.closest('.dx-rr').querySelector('.tw button');
  if (!twisty || !folds(event.key, twisty.getAttribute('aria-expanded') === 'true')) return;
  event.preventDefault();
  twisty.click();
}

/** Arrows on a row's button: up and down go to the row above or below, left and right fold. */
function onArrow(event) {
  const button = event.target.closest?.('#sidebar .dx-rr .nm');
  if (!button || event.metaKey || event.ctrlKey || event.altKey) return;
  if (event.key === 'ArrowUp' || event.key === 'ArrowDown') moveTo(event, button);
  if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') fold(event, button);
}

/** To the open session's row, or the first one. */
export function focusSidebar() {
  const current = document.querySelector('#sidebar .dx-rr.current .nm');
  (current || document.querySelector('#sidebar .dx-rr .nm'))?.focus();
}

export function focusTerminal() {
  document.querySelector('.pane-cell.focused:not([hidden]) .terminal-host textarea')?.focus();
}

/**
 * Calls the handler of 'next' or 'new', or `focusSidebar`, for their keys, before the terminal sees them,
 * and works the arrows. A dialog keeps its keys, also when the focus has left it.
 */
export function useKeys(handlers) {
  const latest = useRef(handlers);
  latest.current = handlers;
  useEffect(() => {
    const act = {
      next: () => latest.current.next?.(),
      new: () => latest.current.new?.(),
      sidebar: focusSidebar,
    };
    const onKey = (event) => {
      if (event.target.closest?.('dialog, [role="dialog"]')) return;
      if (document.querySelector('[role="dialog"][aria-modal="true"]')) return;
      const shortcut = shortcutOf(event, isMac);
      if (!shortcut) return onArrow(event);
      event.preventDefault();
      event.stopPropagation();
      act[shortcut]();
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, []);
}

/** A row that a new order moves in the page loses its focus; this gives it back. Call it in each render. */
export function useKeptFocus() {
  const focused = document.activeElement;
  const row = focused?.closest('#sidebar .dx-rr');
  useLayoutEffect(() => {
    if (row && focused.isConnected && document.activeElement !== focused) focused.focus({preventScroll: true});
  });
}
