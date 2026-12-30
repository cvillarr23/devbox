// Whether the widgets panel shows and is folded, for the whole page. General and the panel's key change it.
import {useEffect, useState} from 'devbox/ui';
import {createStore} from '../settings/store.js';
import {core} from './core.js';

export const panelSettings = createStore({core, defaults: {show: true, folded: false}, what: 'The panel setting'});

/** The settings, or null until they are read: a folded panel must not ask anything before that. */
export function usePanelSettings(store = panelSettings) {
  const [values, setValues] = useState(null);
  useEffect(() => {
    let live = true;
    let read = false;
    const show = () => {
      read = true;
      if (live) setValues(store.get());
    };
    const stop = store.onChange(() => read && show());
    store.load().then(show);
    return () => {
      live = false;
      stop();
    };
  }, []);
  return values;
}
