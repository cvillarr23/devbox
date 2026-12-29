// The terminal's settings for the whole page: one change reaches every open terminal at once.
import {core} from './core.js';
import {oneAtATime} from './one-at-a-time.js';
import {DEFAULTS} from './settings-model.js';

let current = DEFAULTS;
let loading = null;
const listeners = new Set();

export const settings = {
  get: () => current,

  /** Reads them once. Without them the terminals still work, with the defaults. */
  load() {
    loading ??= core.settings().then(
      (saved) => apply(saved),
      (error) => console.error('The settings can’t be read:', error),
    );
    return loading;
  },

  /** Calls LISTENER after each change, until the function that it returns is called. */
  onChange(listener) {
    listeners.add(listener);
    return () => listeners.delete(listener);
  },

  /** Applies CHANGE at once and saves it. ONSAVED gets the error, or null. */
  change(change, onSaved) {
    apply({...current, ...change});
    save({settings: current, onSaved});
  },
};

function apply(next) {
  current = next;
  for (const listener of listeners) listener();
}

const save = oneAtATime(
  ({settings, onSaved}) =>
    core.saveSettings(settings).then(
      () => onSaved(null),
      (error) => onSaved(error),
    ),
  (_, next) => next,
);
