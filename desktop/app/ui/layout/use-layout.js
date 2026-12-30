// The window's layout in the page: loaded once, changed by the model's operations and saved after each change.
import {useEffect, useRef, useState} from 'devbox/ui';
import {oneAtATime} from '../terminal/one-at-a-time.js';
import {focusedPane} from './commands.js';
import {core} from './core.js';
import {parseLayout, sessionKey} from './layout-model.js';
import {keptWith, keptWithout, onScreenSessions, removedKeys, retitled} from './view-model.js';

const BEFORE_LOAD = {layout: null, kept: [], problem: null};

/** The saved layout, or a new one with what was wrong. The file that can't be read stays as it is. */
async function load() {
  try {
    const {layout, problem} = await core.load();
    return {layout: parseLayout(layout), problem: problem && `The saved layout can’t be read. ${problem}`};
  } catch (error) {
    return {layout: parseLayout(null), problem: `The saved layout can’t be read. ${error}`};
  }
}

/** One write at a time, of the newest layout. Gives why the last one failed, or null. */
function useSave(layout, loaded) {
  const save = useRef(null);
  const [failure, setFailure] = useState(null);
  const write = (next) =>
    core.save(next).then(
      () => setFailure(null),
      (error) => setFailure(`The layout isn’t saved. ${error}`),
    );
  save.current ??= oneAtATime(write, (_, next) => next);
  useEffect(() => {
    if (layout && layout !== loaded.current) save.current(layout);
  }, [layout]);
  return failure;
}

function changed(state, change) {
  if (!state.layout) return state;
  const layout = change(state.layout);
  if (layout === state.layout) return state;
  // A session that a change took out of its pane is closed. `park` is for one that another replaced.
  return {...state, layout, kept: keptWithout(state.kept, removedKeys(state.layout, layout))};
}

/**
 * {layout, kept, problem} and what changes them. `apply(change)` closes the terminals of the sessions that
 * CHANGE takes out; `park(change)` keeps them connected. KEPT lists the sessions that have a terminal: those
 * that were on screen while SHOWN, the panes themselves, was true. FOCUSED is the session of the focused pane,
 * or null while the panes are covered.
 */
export function useLayout(shown) {
  const [state, setState] = useState(BEFORE_LOAD);
  const loaded = useRef(null);
  useEffect(() => {
    load().then(({layout, problem}) => {
      loaded.current = layout;
      setState({layout, kept: [], problem});
    });
  }, []);
  const unsaved = useSave(state.layout, loaded);
  useEffect(() => {
    if (!shown) return;
    setState((before) => {
      if (!before.layout) return before;
      const kept = keptWith(before.kept, onScreenSessions(before.layout));
      return kept === before.kept ? before : {...before, kept};
    });
  }, [shown, state.layout]);
  const apply = (change) => setState((before) => changed(before, change));
  const park = (change) =>
    setState((before) => {
      const next = changed(before, change);
      return next === before ? before : {...next, kept: before.kept};
    });
  const drop = (session) => setState((before) => ({...before, kept: keptWithout(before.kept, [sessionKey(session)])}));
  const retitle = (titleOf) => apply((layout) => retitled(layout, titleOf));
  const focused = shown && state.layout ? focusedPane(state.layout).session : null;
  return {...state, problem: unsaved ?? state.problem, focused, apply, park, drop, retitle};
}
