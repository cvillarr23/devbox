// The page's one key listener: runs the command the effective keymap gives a key, before the terminal sees it.
import {useEffect, useRef} from 'devbox/ui';
import {POPUP_SELECTOR} from '../settings/open.js';
import {dispatchKey} from './dispatch.js';

function ownsKeys(event) {
  if (event.target.closest?.(POPUP_SELECTOR)) return true;
  return !!document.querySelector('[aria-modal="true"], dialog[open]');
}

/** Calls ONCOMMAND with the command id for a bound key. A dialog or menu keeps its keys. */
export function useKeymapKeys(keymap, onCommand) {
  const latest = useRef(keymap);
  latest.current = keymap;
  const run = useRef(onCommand);
  run.current = onCommand;
  useEffect(() => {
    const onKey = (event) => {
      if (ownsKeys(event)) return;
      dispatchKey(event, latest.current, (command) => run.current(command));
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, []);
}
