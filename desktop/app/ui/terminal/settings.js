// The terminal's settings for the whole page: one change reaches every open terminal at once.
import {core} from './core.js';
import {oneAtATime} from './one-at-a-time.js';
import {DEFAULTS} from './settings-model.js';

const NONE_UNREADABLE = {file: false, keys: []};

let current = DEFAULTS;
let unreadable = NONE_UNREADABLE;
let loadFailure = null;
let loaded = false;
let early = null;
let loading = null;
const listeners = new Set();

function notify() {
  for (const listener of listeners) listener();
}

function apply(next) {
  current = next;
  notify();
}

/** Saves SNAPSHOT, clears the read warnings when it works, and calls each CALLBACK with the error or null. */
function saveSnapshot(snapshot, callbacks) {
  save({
    settings: snapshot,
    onSaved: (error) => {
      if (!error) {
        unreadable = NONE_UNREADABLE;
        loadFailure = null;
        notify();
      }
      for (const callback of callbacks) callback?.(error);
    },
  });
}

/** Keeps CHANGE for the first answer, so a change before the read doesn't overwrite saved values. */
function keepEarly(change, onSaved) {
  early ??= {changes: {}, callbacks: []};
  early.changes = {...early.changes, ...change};
  if (onSaved) early.callbacks.push(onSaved);
}

/** Applies any early changes over ANSWER and saves them; otherwise takes ANSWER as it is. */
function acceptAnswer(answer) {
  loaded = true;
  unreadable = answer.unreadable || NONE_UNREADABLE;
  loadFailure = null;
  if (!early) {
    apply(answer.settings);
    return;
  }
  const {changes, callbacks} = early;
  early = null;
  const merged = {...answer.settings, ...changes};
  apply(merged);
  saveSnapshot(merged, callbacks);
}

/** No answer came, so any early changes save over the defaults. */
function acceptFailure(error) {
  loaded = true;
  loadFailure = error;
  console.error('The settings can’t be read:', error);
  notify();
  if (!early) return;
  const {callbacks} = early;
  early = null;
  saveSnapshot(current, callbacks);
}

export const settings = {
  get: () => current,

  /** What the core could not read in `settings.toml`, as `{file, keys}`. */
  problems: () => unreadable,

  /** Why the settings could not be read at all, or null after a good read. */
  failure: () => loadFailure,

  /**
   * Reads them once. Without them the terminals still work, with the defaults. A change made before
   * the read finishes is applied over the answer and then saved.
   */
  load() {
    loading ??= core.settings().then(acceptAnswer, acceptFailure);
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
    if (!loaded) {
      keepEarly(change, onSaved);
      return;
    }
    saveSnapshot(current, onSaved ? [onSaved] : []);
  },
};

const save = oneAtATime(
  ({settings, onSaved}) =>
    core.saveSettings(settings).then(
      () => onSaved(null),
      (error) => onSaved(error),
    ),
  (_, next) => next,
);
