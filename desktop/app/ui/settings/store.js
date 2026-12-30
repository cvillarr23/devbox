// One table of the app's settings for the whole page: read once from the Rust core, saved on every change.
const NONE_UNREADABLE = {file: false, keys: []};

/**
 * CORE is {settings, saveSettings}, the core's commands for the table. DEFAULTS are its values until they are
 * read. WHAT names it in the log.
 */
export function createStore({core, defaults, what}) {
  let current = defaults;
  let unreadable = NONE_UNREADABLE;
  let loadFailure = null;
  let loaded = false;
  let early = null;
  let loading = null;
  let queue = Promise.resolve();
  const listeners = new Set();

  function notify() {
    for (const listener of listeners) listener();
  }

  function apply(next) {
    current = {...defaults, ...next};
    notify();
  }

  /** Saves SNAPSHOT, clears the read warnings when it works, and calls each CALLBACK with the error or null. */
  function saveSnapshot(snapshot, callbacks) {
    queue = queue
      .then(() => core.saveSettings(snapshot))
      .then(
        () => {
          unreadable = NONE_UNREADABLE;
          loadFailure = null;
          notify();
          for (const callback of callbacks) callback?.(null);
        },
        (error) => {
          for (const callback of callbacks) callback?.(error);
        },
      );
  }

  function keepEarly(change, onSaved) {
    early ??= {changes: {}, callbacks: []};
    early.changes = {...early.changes, ...change};
    if (onSaved) early.callbacks.push(onSaved);
  }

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
    const merged = {...defaults, ...answer.settings, ...changes};
    apply(merged);
    saveSnapshot(merged, callbacks);
  }

  function acceptFailure(error) {
    loaded = true;
    loadFailure = error;
    console.error(`${what} can’t be read:`, error);
    notify();
    if (!early) return;
    const {callbacks} = early;
    early = null;
    saveSnapshot(current, callbacks);
  }

  return {
    get: () => current,
    problems: () => unreadable,
    failure: () => loadFailure,

    load() {
      if (!loading) {
        let request;
        try {
          request = core.settings();
        } catch (error) {
          request = Promise.reject(error);
        }
        loading = request.then(acceptAnswer, acceptFailure);
      }
      return loading;
    },

    onChange(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },

    change(change, onSaved) {
      apply({...current, ...change});
      if (!loaded) {
        keepEarly(change, onSaved);
        return;
      }
      saveSnapshot(current, onSaved ? [onSaved] : []);
    },
  };
}
