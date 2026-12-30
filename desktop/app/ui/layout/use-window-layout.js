// What the window does with its layout: the session with the keyboard, opening one, and the keys.
import {useEffect} from 'devbox/ui';
import {core as sessions} from '../sidebar/core.js';
import {focusSidebar} from '../sidebar/keyboard.js';
import {focusedPane, run} from './commands.js';
import {startDrag} from './drag.js';
import {applyDrop} from './drop-model.js';
import {open} from './layout-model.js';
import {inNewTab, isUntouched, savedOf, withChildren} from './open-model.js';
import {useLayoutKeys} from './use-layout-keys.js';
import {useLayout} from './use-layout.js';

/**
 * SHOWN false while Settings or the Overview covers the panes; REVEAL uncovers them. OPENSESSION also marks
 * the session as seen.
 */
export function useWindowLayout(gateways, shown, reveal) {
  const panes = useLayout(shown);
  const {layout} = panes;
  useEffect(() => {
    panes.retitle((saved) => savedOf(gateways, saved)?.title);
  }, [gateways, !!layout]);
  useLayoutKeys(shown, (command) => panes.apply((before) => run(before, command)));
  const openSession = (key) => {
    const session = savedOf(gateways, key);
    if (!session) return;
    panes.park((before) => open(before, session));
    sessions.ack(key).catch((problem) => console.error('The session isn’t marked as seen:', problem));
  };
  /** A drop keeps a replaced session connected, as opening another one does. */
  const grab = (event, label, source) =>
    startDrag(event, label, (target) => panes.park((before) => applyDrop(before, source, target)));
  // What a row of the sidebar can ask for besides being opened.
  const revealing = (change) => (key) => {
    reveal();
    panes.apply((before) => change(before, gateways, key));
  };
  const rowActions = {
    grab: (event, key) => {
      const session = savedOf(gateways, key);
      if (session) grab(event, session.title, {kind: 'session', session});
    },
    newTab: revealing(inNewTab),
    withChildren: revealing(withChildren),
  };
  return {
    ...panes,
    rowActions,
    grab,
    shown,
    openSession,
    choose: focusSidebar,
    current: layout ? focusedPane(layout).session : null,
    welcome: !!layout && isUntouched(layout),
  };
}
