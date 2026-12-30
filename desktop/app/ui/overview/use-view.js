// Which of the Overview and the panes the window shows, at launch and after.
import {useEffect, useRef, useState} from 'devbox/ui';
import {startup} from '../settings/startup.js';
import {startupChoice} from './startup-model.js';

/** Calls DONE once the startup settings have been read, or could not be. */
function useStartupSettings() {
  const [ready, setReady] = useState(false);
  useEffect(() => {
    let alive = true;
    startup
      .load()
      .catch(() => {})
      .then(() => {
        if (alive) setReady(true);
      });
    return () => {
      alive = false;
    };
  }, []);
  return ready;
}

/**
 * {view, starting} and what changes them. VIEW is 'overview' or 'panes'; STARTING holds until the launch
 * view is decided, or the user picks one first.
 */
export function useView() {
  const [view, setView] = useState('overview');
  const [starting, setStarting] = useState(true);
  const decided = useRef(false);
  const show = (next) => {
    decided.current = true;
    setStarting(false);
    setView(next);
  };
  return {view, starting, decided, show};
}

/** Picks the launch view once the settings, and LAYOUT if it is to be restored, are read. */
export function useOpenOn({decided, show}, layout) {
  const ready = useStartupSettings();
  const choice = startupChoice({openOn: ready ? startup.get().openOn : null, layout});
  useEffect(() => {
    if (decided.current || choice === 'wait') return;
    show(choice === 'layout' ? 'panes' : 'overview');
  }, [choice]);
}
