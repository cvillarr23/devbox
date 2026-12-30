// Open state for the Settings page, and the ways to open it that belong to the whole window.
import {useEffect, useState} from 'devbox/ui';
import {sections} from './sections.js';

const MENU_EVENT = 'settings-open';
const first = sections[0].id;

/** A dialog or an open menu that keeps its own keys, Escape included, while it is open. */
export const POPUP_SELECTOR = 'dialog, [role="dialog"], [aria-modal="true"], [role="menu"]';

const isMac = () => navigator.platform.startsWith('Mac');
const known = (id) => sections.some((section) => section.id === id);

function requestedSection(id) {
  return known(id) ? id : first;
}

/** Ctrl+, on Linux and other non-macOS systems; macOS uses the app menu's item. */
function useShortcut(open) {
  useEffect(() => {
    if (isMac()) return undefined;
    const onKey = (event) => {
      if (event.target.closest?.(POPUP_SELECTOR)) return;
      const plain = !event.metaKey && !event.altKey && !event.shiftKey;
      if (event.key !== ',' || !event.ctrlKey || !plain || event.defaultPrevented) return;
      event.preventDefault();
      open();
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, []);
}

/** The macOS app menu's Settings… item (desktop/app/src/main.rs) tells the page through this event. */
function useMenuEvent(open) {
  useEffect(() => {
    const listen = window.__TAURI__ && window.__TAURI__.event && window.__TAURI__.event.listen;
    if (!listen) return undefined;
    let gone = false;
    let stop = null;
    listen(MENU_EVENT, () => open())
      .then((unlisten) => {
        if (gone) unlisten();
        else stop = unlisten;
      })
      .catch((error) => console.error('The settings menu can’t be heard:', error));
    return () => {
      gone = true;
      if (stop) stop();
    };
  }, []);
}

/** Section open in the page (null when closed), and the ways to open, pick and close it. */
export function useSettings() {
  const [section, setSection] = useState(null);
  const open = (id) => setSection(requestedSection(id));
  const close = () => setSection(null);
  useShortcut(open);
  useMenuEvent(open);
  return {section, open, close, setSection};
}
