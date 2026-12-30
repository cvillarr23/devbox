// The layout's keys on the window, before the terminal sees them. A dialog keeps its keys.
import {useEffect, useRef} from 'devbox/ui';
import {POPUP_SELECTOR} from '../settings/open.js';
import {commandOf} from './keys.js';

const isMac = navigator.platform.startsWith('Mac');

/** Calls ONCOMMAND with the command of a key, while ACTIVE. */
export function useLayoutKeys(active, onCommand) {
  const latest = useRef(null);
  latest.current = active ? onCommand : null;
  useEffect(() => {
    const onKey = (event) => {
      if (!latest.current || event.target.closest?.(POPUP_SELECTOR)) return;
      const command = commandOf(event, isMac);
      if (!command) return;
      event.preventDefault();
      event.stopPropagation();
      latest.current(command);
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, []);
}
