// Keymap parsing, resolution and matching. No DOM, so node tests cover it.

const MODIFIER_ORDER = ['meta', 'ctrl', 'alt', 'shift'];
const MODIFIER_ALIASES = {cmd: 'meta', command: 'meta', super: 'meta', control: 'ctrl', opt: 'alt', option: 'alt'};
const MODIFIER_FLAGS = {meta: 'metaKey', ctrl: 'ctrlKey', alt: 'altKey', shift: 'shiftKey'};

const PUNCTUATION = {
  '[': 'bracketleft',
  ']': 'bracketright',
  ',': 'comma',
  '.': 'period',
  '/': 'slash',
  '-': 'minus',
  '=': 'equal',
  ';': 'semicolon',
  "'": 'quote',
  '\\': 'backslash',
  '`': 'backquote',
};

const NAMED_KEYS = {
  arrowleft: 'ArrowLeft',
  arrowright: 'ArrowRight',
  arrowup: 'ArrowUp',
  arrowdown: 'ArrowDown',
  pageup: 'PageUp',
  pagedown: 'PageDown',
  home: 'Home',
  end: 'End',
  enter: 'Enter',
  escape: 'Escape',
  esc: 'Escape',
  tab: 'Tab',
  backspace: 'Backspace',
  delete: 'Delete',
  insert: 'Insert',
  space: 'Space',
  bracketleft: 'BracketLeft',
  bracketright: 'BracketRight',
  comma: 'Comma',
  period: 'Period',
  slash: 'Slash',
  minus: 'Minus',
  equal: 'Equal',
  semicolon: 'Semicolon',
  quote: 'Quote',
  backslash: 'Backslash',
  backquote: 'Backquote',
};

const KEY_LABELS = {
  arrowleft: '←',
  arrowright: '→',
  arrowup: '↑',
  arrowdown: '↓',
  pageup: 'PageUp',
  pagedown: 'PageDown',
  home: 'Home',
  end: 'End',
  enter: 'Enter',
  escape: 'Esc',
  tab: 'Tab',
  backspace: 'Backspace',
  delete: 'Delete',
  insert: 'Insert',
  space: 'Space',
  bracketleft: '[',
  bracketright: ']',
  comma: ',',
  period: '.',
  slash: '/',
  minus: '-',
  equal: '=',
  semicolon: ';',
  quote: "'",
  backslash: '\\',
  backquote: '`',
};

const MODIFIER_LABELS = {
  mac: {meta: 'Cmd', ctrl: 'Ctrl', alt: 'Alt', shift: 'Shift'},
  other: {meta: 'Meta', ctrl: 'Ctrl', alt: 'Alt', shift: 'Shift'},
};

function keyOf(token) {
  if (/^[a-z]$/.test(token)) return {key: token, code: `Key${token.toUpperCase()}`};
  if (/^[0-9]$/.test(token)) return {key: token, code: `Digit${token}`};
  if (/^f([1-9]|1[0-2])$/.test(token)) return {key: token.toUpperCase(), code: token.toUpperCase()};
  if (NAMED_KEYS[token]) return {key: token, code: NAMED_KEYS[token]};
  return null;
}

/**
 * A chord as `{mods, key, code}`, or null when it has an unknown modifier or key. Modifiers are in
 * display order, and the key may be a name such as `bracketleft` or a single character.
 */
export function parseChord(text) {
  if (typeof text !== 'string' || !text.trim()) return null;
  const tokens = text.toLowerCase().split('+');
  const rawKey = tokens.pop();
  if (!rawKey) return null;
  const key = PUNCTUATION[rawKey] || rawKey;
  const parsedKey = keyOf(key);
  if (!parsedKey) return null;
  const mods = [];
  for (const token of tokens) {
    const mod = MODIFIER_ALIASES[token] || token;
    if (!MODIFIER_ORDER.includes(mod) || mods.includes(mod)) return null;
    mods.push(mod);
  }
  mods.sort((a, b) => MODIFIER_ORDER.indexOf(a) - MODIFIER_ORDER.indexOf(b));
  return {mods, key: parsedKey.key, code: parsedKey.code};
}

/** Whether EVENT is exactly CHORD: every modifier matters, none may be left out. */
export function matchesChord(chord, event) {
  if (!chord || !event) return false;
  const wanted = new Set(chord.mods);
  for (const [mod, flag] of Object.entries(MODIFIER_FLAGS)) {
    if (!!event[flag] !== wanted.has(mod)) return false;
  }
  const key = (event.key || '').toLowerCase();
  const wantedKey = chord.key.toLowerCase();
  // A plain letter is the user's layout; its physical code belongs to another key on Dvorak and Colemak.
  if (/^[a-z]$/.test(key)) return key === wantedKey;
  const code = (event.code || '').toLowerCase();
  return key === wantedKey || (!!code && code === chord.code.toLowerCase());
}

/** The same chord is one key, whatever order its modifiers were written in. */
export function chordKey(chord) {
  return `${[...chord.mods].sort().join('+')}|${chord.key}`;
}

/** A chord as words, for the help sheet and messages. */
export function formatChord(chord, isMac) {
  if (!chord) return '';
  const labels = MODIFIER_LABELS[isMac ? 'mac' : 'other'];
  const key =
    chord.key.length === 1 && /[a-z0-9]/.test(chord.key)
      ? chord.key.toUpperCase()
      : (KEY_LABELS[chord.key] ?? chord.key);
  return [...chord.mods.map((mod) => labels[mod]), key].join('+');
}

/** Whether the terminal normally needs this chord (and will lose it when the keymap binds it). */
export function terminalNeeds(chord) {
  if (!chord) return false;
  const mods = new Set(chord.mods);
  if (!mods.size && chord.key === 'escape') return true;
  if (!mods.has('ctrl') || mods.has('meta') || mods.has('shift')) return false;
  return (
    /^[a-z]$/.test(chord.key) || ['bracketleft', 'bracketright', 'backslash', 'slash', 'space'].includes(chord.key)
  );
}

function defaultChord(command, isMac) {
  const text = command.defaults?.[isMac ? 'mac' : 'linux'];
  return parseChord(text);
}

function textOf(chord, isMac) {
  return formatChord(chord, isMac);
}

function problemOf(kind, command, chord, isMac, extra = {}) {
  const where = `“${textOf(chord, isMac)}”`;
  const text =
    kind === 'terminal'
      ? `The keymap binds ${where} to “${command}”, but the terminal normally needs it.`
      : `The chord ${where} for “${command}” is also used by ${extra.others.join(', ')}.`;
  return {kind, command, chord: textOf(chord, isMac), text};
}

/**
 * The bindings in effect for COMMANDS with FILE_BINDINGS over their defaults. A bad entry is named
 * and leaves its default in place. A chord that two commands want is refused rather than letting
 * one action silently take another's key.
 */
export function resolveKeymap(commands, fileBindings, isMac) {
  const known = new Map(commands.map((command) => [command.id, command]));
  const problems = [];
  const warnings = [];
  const overrides = new Map();

  for (const [id, raw] of Object.entries(fileBindings || {})) {
    if (!known.has(id)) {
      problems.push({
        kind: 'unknown-command',
        command: id,
        chord: raw,
        text: `Unknown command “${id}” in keymap.toml.`,
      });
      continue;
    }
    const chord = parseChord(raw);
    if (!chord) {
      problems.push({
        kind: 'bad-chord',
        command: id,
        chord: raw,
        text: `The chord “${raw}” for “${id}” can’t be read.`,
      });
      continue;
    }
    overrides.set(id, chord);
  }

  const accepted = new Set(overrides.keys());
  for (;;) {
    const candidates = new Map();
    for (const command of commands) {
      const chord = accepted.has(command.id) ? overrides.get(command.id) : defaultChord(command, isMac);
      if (chord) candidates.set(command.id, chord);
    }
    const groups = new Map();
    for (const [id, chord] of candidates) {
      const key = chordKey(chord);
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(id);
    }
    const conflicts = [...groups.values()].filter((ids) => ids.length > 1 && ids.some((id) => accepted.has(id)));
    if (!conflicts.length) break;
    for (const ids of conflicts) {
      for (const id of ids.filter((each) => accepted.has(each))) {
        accepted.delete(id);
        const others = ids.filter((each) => each !== id);
        problems.push({
          kind: 'conflict',
          command: id,
          chord: textOf(candidates.get(id), isMac),
          text: `The chord “${textOf(candidates.get(id), isMac)}” for “${id}” is also used by ${others.join(', ')}.`,
        });
      }
    }
  }

  const bindings = [];
  const byId = new Map();
  for (const command of commands) {
    const fromFile = accepted.has(command.id);
    const chord = fromFile ? overrides.get(command.id) : defaultChord(command, isMac);
    if (!chord) continue;
    const binding = {command, chord, fromFile, defaultChord: defaultChord(command, isMac)};
    bindings.push(binding);
    byId.set(command.id, binding);
    if (fromFile && terminalNeeds(chord)) warnings.push(problemOf('terminal', command.id, chord, isMac));
  }
  return {bindings, byId, problems, warnings};
}

/** The command id EVENT asks for, or null. */
export function commandForEvent(keymap, event) {
  const found = keymap.bindings.find((binding) => matchesChord(binding.chord, event));
  return found ? found.command.id : null;
}

/** The bound commands grouped for the help sheet, in the command table's order. */
export function helpGroups(keymap, isMac) {
  const groups = new Map();
  for (const binding of keymap.bindings) {
    const title = binding.command.group || 'App';
    if (!groups.has(title)) groups.set(title, []);
    groups.get(title).push({
      id: binding.command.id,
      title: binding.command.title,
      keys: formatChord(binding.chord, isMac),
    });
  }
  return [...groups].map(([title, rows]) => ({title, rows}));
}
