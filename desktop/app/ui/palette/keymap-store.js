// The effective keymap for the whole page: read once at launch, and on Reload from Settings.
import {useEffect, useState} from 'devbox/ui';
import {COMMANDS} from './commands.js';
import {keymapCore} from './keymap-core.js';
import {resolveKeymap} from './keymap.js';

const isMac = () => typeof navigator !== 'undefined' && !!navigator.platform?.startsWith('Mac');
export const platform = isMac();

function withNotes(keymap, notes) {
  return {...keymap, problems: [...notes, ...keymap.problems]};
}

function readAnswer(answer) {
  const unresolved = answer?.unreadable || {};
  const notes = [];
  if (unresolved.file)
    notes.push({
      kind: 'file',
      text: 'The keymap file couldn’t be read. The app uses the defaults and leaves the file as it is.',
    });
  for (const command of unresolved.keys || [])
    notes.push({
      kind: 'bad-entry',
      command,
      text: `The value for “${command}” in keymap.toml can’t be read.`,
    });
  return withNotes(resolveKeymap(COMMANDS, answer?.bindings || {}, platform), notes);
}

const defaults = withNotes(resolveKeymap(COMMANDS, {}, platform), []);
let state = {keymap: defaults, failure: null, loaded: false};
let loading = null;
let generation = 0;
const listeners = new Set();

function setState(next) {
  state = next;
  for (const listener of listeners) listener(state);
}

function load() {
  if (loading) return loading;
  const mine = ++generation;
  loading = Promise.resolve()
    .then(() => keymapCore.read())
    .then(
      (answer) => {
        if (mine !== generation) return state;
        setState({keymap: readAnswer(answer), failure: null, loaded: true});
        return state;
      },
      (error) => {
        if (mine !== generation) return state;
        const keymap = withNotes(defaults, [
          {kind: 'error', text: `The keymap file couldn’t be read: ${String(error)}`},
        ]);
        setState({keymap, failure: error, loaded: true});
        return state;
      },
    )
    .finally(() => {
      if (mine === generation) loading = null;
    });
  return loading;
}

export const keymapStore = {
  get: () => state,
  load,
  reload() {
    generation += 1;
    loading = null;
    return load();
  },
  reset() {
    generation += 1;
    loading = null;
    setState({keymap: defaults, failure: null, loaded: false});
  },
};

export function useKeymap() {
  const [value, setValue] = useState(keymapStore.get());
  useEffect(() => {
    const listener = (next) => setValue(next);
    listeners.add(listener);
    setValue(keymapStore.get());
    keymapStore.load();
    return () => listeners.delete(listener);
  }, []);
  return value;
}
