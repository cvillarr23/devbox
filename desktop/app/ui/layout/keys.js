// The keys of the splits and tabs, as one table so that a keymap can replace it. No DOM, so node tests cover it.
// Elsewhere than macOS the chords have Ctrl+Shift or Alt+Shift, since a program in the terminal may want the rest.

const ARROWS = {arrowleft: 'left', arrowright: 'right', arrowup: 'up', arrowdown: 'down'};
const byArrow = (name, mac, linux) =>
  Object.entries(ARROWS).map(([key, to]) => ({command: {name, to}, mac: `${mac}+${key}`, linux: `${linux}+${key}`}));

export const BINDINGS = [
  {command: {name: 'split', to: 'right'}, mac: 'meta+d', linux: 'ctrl+shift+d'},
  {command: {name: 'split', to: 'bottom'}, mac: 'meta+shift+d', linux: 'ctrl+shift+s'},
  // Cmd+W is the window menu's.
  {command: {name: 'close'}, mac: 'meta+shift+w', linux: 'ctrl+shift+w'},
  {command: {name: 'new-tab'}, mac: 'meta+t', linux: 'ctrl+shift+t'},
  {command: {name: 'to-new-tab'}, mac: 'meta+shift+t', linux: 'ctrl+shift+m'},
  {command: {name: 'tab', to: -1}, mac: 'meta+shift+bracketleft', linux: 'ctrl+pageup'},
  {command: {name: 'tab', to: 1}, mac: 'meta+shift+bracketright', linux: 'ctrl+pagedown'},
  {command: {name: 'zoom'}, mac: 'meta+shift+enter', linux: 'ctrl+shift+enter'},
  ...byArrow('focus', 'meta+alt', 'ctrl+shift'),
  ...byArrow('swap', 'meta+alt+shift', 'ctrl+shift+alt'),
  ...byArrow('resize', 'meta+ctrl', 'alt+shift'),
];

const MODIFIERS = {meta: 'metaKey', ctrl: 'ctrlKey', alt: 'altKey', shift: 'shiftKey'};

/** A chord's key is the event's key, or for the brackets its place on the keyboard: Shift changes what they type. */
function matches(chord, event) {
  const parts = chord.split('+');
  const key = parts.pop();
  const held = Object.entries(MODIFIERS).every(([name, flag]) => !!event[flag] === parts.includes(name));
  return held && (event.key.toLowerCase() === key || (event.code || '').toLowerCase() === key);
}

/** The command EVENT asks for, or null when the key is not the layout's. */
export function commandOf(event, isMac) {
  const found = BINDINGS.find((binding) => matches(isMac ? binding.mac : binding.linux, event));
  return found ? found.command : null;
}
