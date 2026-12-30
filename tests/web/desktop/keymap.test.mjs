// The keymap file over the commands table: chords, replacements, conflicts, the help list and dispatch.
import assert from 'node:assert/strict';
import test from 'node:test';
import {vendor} from '../ui/_load.mjs';

const load = (name) => import(new URL(`../../../desktop/app/ui/palette/${name}`, import.meta.url).href);
const {parseChord, matchesChord, formatChord, terminalNeeds, resolveKeymap, commandForEvent, helpGroups} =
  await load('keymap.js');
const {dispatchKey} = await load('dispatch.js');
const {HelpSheet} = await load('help.js');
const {html} = await import('devbox/ui');
const {render} = await vendor('preact/render-to-string.module.js');

const event = (key, mods = '', code = '') => ({
  key,
  code,
  metaKey: mods.includes('meta'),
  ctrlKey: mods.includes('ctrl'),
  altKey: mods.includes('alt'),
  shiftKey: mods.includes('shift'),
  defaultPrevented: false,
  prevented: false,
  stopped: false,
  preventDefault() {
    this.prevented = true;
    this.defaultPrevented = true;
  },
  stopPropagation() {
    this.stopped = true;
  },
});

const commands = [
  {id: 'layout.split-right', title: 'Split right', group: 'Panes', defaults: {mac: 'meta+d', linux: 'ctrl+shift+d'}},
  {
    id: 'layout.split-down',
    title: 'Split down',
    group: 'Panes',
    defaults: {mac: 'meta+shift+d', linux: 'ctrl+shift+s'},
  },
  {id: 'layout.close', title: 'Close pane', group: 'Panes', defaults: {mac: 'meta+shift+w', linux: 'ctrl+shift+w'}},
  {
    id: 'session.help',
    title: 'Keyboard shortcuts',
    group: 'App',
    defaults: {mac: 'meta+shift+slash', linux: 'ctrl+shift+slash'},
  },
];

test('chords read modifiers and keys, including shifted punctuation', () => {
  const bracket = parseChord('meta+shift+bracketleft');
  assert.ok(bracket);
  assert.equal(matchesChord(bracket, event('{', 'meta shift', 'BracketLeft')), true);
  assert.equal(matchesChord(bracket, event('{', 'meta', 'BracketLeft')), false);

  const digit = parseChord('meta+shift+1');
  assert.ok(digit);
  assert.equal(matchesChord(digit, event('!', 'meta shift', 'Digit1')), true);
  assert.equal(matchesChord(digit, event('1', 'meta', 'Digit1')), false);
});

test('letter chords follow the layout key, while punctuation still uses the physical code', () => {
  assert.equal(matchesChord(parseChord('meta+w'), event('w', 'meta', 'Comma')), true);
  assert.equal(matchesChord(parseChord('meta+comma'), event('w', 'meta', 'Comma')), false);
  assert.equal(matchesChord(parseChord('meta+d'), event('s', 'meta', 'KeyD')), false);
  assert.equal(matchesChord(parseChord('meta+s'), event('s', 'meta', 'KeyD')), true);
  assert.equal(matchesChord(parseChord('meta+c'), event('с', 'meta', 'KeyC')), true);
  assert.equal(matchesChord(parseChord('meta+shift+bracketleft'), event('{', 'meta shift', 'BracketLeft')), true);
});

test('a failed keymap read is shown once in Settings', async () => {
  const {keymapStore} = await load('keymap-store.js');
  const {KeymapSection} = await import(
    new URL('../../../desktop/app/ui/settings/keymap-section.js', import.meta.url).href
  );
  const previous = globalThis.window;
  globalThis.window = {__TAURI__: {core: {invoke: () => Promise.reject(new Error('gateway down'))}}};
  try {
    keymapStore.reset();
    await keymapStore.reload();
    const out = render(html`
      <${KeymapSection} />
    `);
    assert.equal((out.match(/couldn’t be read/g) || []).length, 1);
    assert.match(out, /gateway down/);
  } finally {
    if (previous === undefined) delete globalThis.window;
    else globalThis.window = previous;
  }
});

test('a chord that cannot be read is refused', () => {
  assert.equal(parseChord('ctrl+'), null);
  assert.equal(parseChord('hyper+a'), null);
  assert.equal(parseChord('ctrl+ctrl+a'), null);
  assert.equal(parseChord('ctrl+notakey'), null);
});

test('formats chords for each platform', () => {
  assert.equal(formatChord(parseChord('meta+shift+bracketleft'), true), 'Cmd+Shift+[');
  assert.equal(formatChord(parseChord('ctrl+alt+pageup'), false), 'Ctrl+Alt+PageUp');
});

test('terminal keys are reported, but keys with a safe modifier are not', () => {
  assert.equal(terminalNeeds(parseChord('ctrl+c')), true);
  assert.equal(terminalNeeds(parseChord('ctrl+r')), true);
  assert.equal(terminalNeeds(parseChord('escape')), true);
  assert.equal(terminalNeeds(parseChord('ctrl+shift+c')), false);
  assert.equal(terminalNeeds(parseChord('meta+c')), false);
  assert.equal(terminalNeeds(parseChord('alt+r')), false);
});

test('a valid file entry replaces its default and keeps the rest', () => {
  const keymap = resolveKeymap(commands, {'layout.split-right': 'meta+alt+x'}, true);
  assert.equal(keymap.problems.length, 0);
  assert.equal(keymap.warnings.length, 0);
  assert.equal(commandForEvent(keymap, event('x', 'meta alt')), 'layout.split-right');
  assert.equal(commandForEvent(keymap, event('d', 'meta')), null);
  assert.equal(commandForEvent(keymap, event('D', 'meta shift')), 'layout.split-down');
  assert.equal(keymap.byId.get('layout.split-right').fromFile, true);
});

test('an unknown command and an unreadable chord are named and keep the default', () => {
  const keymap = resolveKeymap(commands, {'layout.nope': 'meta+q', 'layout.split-right': 'meta+shift+fun'}, true);
  assert.deepEqual(
    keymap.problems.map((problem) => problem.kind),
    ['unknown-command', 'bad-chord'],
  );
  assert.equal(keymap.problems[0].command, 'layout.nope');
  assert.equal(keymap.problems[1].command, 'layout.split-right');
  assert.equal(commandForEvent(keymap, event('d', 'meta')), 'layout.split-right');
});

test('a user chord that collides with another default is refused, and that default stays', () => {
  const keymap = resolveKeymap(commands, {'layout.split-right': 'meta+shift+d'}, true);
  assert.equal(keymap.problems.length, 1);
  assert.equal(keymap.problems[0].kind, 'conflict');
  assert.equal(keymap.problems[0].command, 'layout.split-right');
  assert.equal(commandForEvent(keymap, event('d', 'meta')), 'layout.split-right');
  assert.equal(commandForEvent(keymap, event('D', 'meta shift')), 'layout.split-down');
});

test('a default chord can be taken when its command is rebound in the same file', () => {
  const keymap = resolveKeymap(
    commands,
    {'layout.split-right': 'meta+shift+d', 'layout.split-down': 'meta+alt+x'},
    true,
  );
  assert.equal(keymap.problems.length, 0);
  assert.equal(commandForEvent(keymap, event('D', 'meta shift')), 'layout.split-right');
  assert.equal(commandForEvent(keymap, event('x', 'meta alt')), 'layout.split-down');
  assert.equal(commandForEvent(keymap, event('d', 'meta')), null);
});

test('two file entries that ask for the same chord are both refused', () => {
  const keymap = resolveKeymap(commands, {'layout.split-right': 'meta+alt+x', 'layout.close': 'meta+alt+x'}, true);
  assert.equal(keymap.problems.length, 2);
  assert.ok(keymap.problems.every((problem) => problem.kind === 'conflict'));
  assert.equal(commandForEvent(keymap, event('x', 'meta alt')), null);
  assert.equal(commandForEvent(keymap, event('d', 'meta')), 'layout.split-right');
  assert.equal(commandForEvent(keymap, event('w', 'meta shift')), 'layout.close');
});

test('taking a terminal key is allowed but warned about', () => {
  const keymap = resolveKeymap(commands, {'layout.split-right': 'ctrl+c'}, false);
  assert.equal(keymap.problems.length, 0);
  assert.equal(keymap.warnings.length, 1);
  assert.equal(keymap.warnings[0].kind, 'terminal');
  assert.equal(keymap.warnings[0].command, 'layout.split-right');
  assert.equal(commandForEvent(keymap, event('c', 'ctrl')), 'layout.split-right');
});

test('the help groups list the active binding after a rebinding', () => {
  const keymap = resolveKeymap(commands, {'layout.split-right': 'meta+alt+x'}, true);
  const groups = helpGroups(keymap, true);
  assert.deepEqual(
    groups.map((group) => group.title),
    ['Panes', 'App'],
  );
  const panes = groups.find((group) => group.title === 'Panes');
  assert.deepEqual(
    panes.rows.map((row) => [row.id, row.keys]),
    [
      ['layout.split-right', 'Cmd+Alt+X'],
      ['layout.split-down', 'Cmd+Shift+D'],
      ['layout.close', 'Cmd+Shift+W'],
    ],
  );
});

test('dispatch runs a bound command and leaves unbound keys to the terminal', () => {
  const keymap = resolveKeymap(commands, {}, true);
  const ran = [];
  const bound = event('d', 'meta');
  assert.equal(
    dispatchKey(bound, keymap, (id) => ran.push(id)),
    true,
  );
  assert.deepEqual(ran, ['layout.split-right']);
  assert.equal(bound.prevented, true);
  assert.equal(bound.stopped, true);

  for (const unbound of [event('c', 'ctrl'), event('r', 'ctrl'), event('Escape')]) {
    assert.equal(
      dispatchKey(unbound, keymap, (id) => ran.push(id)),
      false,
    );
    assert.equal(unbound.prevented, false);
    assert.equal(unbound.stopped, false);
  }
});

test('dispatch does not take keys from an open dialog', () => {
  const keymap = resolveKeymap(commands, {}, true);
  const pressed = event('d', 'meta');
  assert.equal(
    dispatchKey(pressed, keymap, () => assert.fail('ran'), {blocked: true}),
    false,
  );
  assert.equal(pressed.prevented, false);
});

test('the app command table has no default conflicts', async () => {
  const {COMMANDS} = await load('commands.js');
  for (const isMac of [true, false]) {
    const keymap = resolveKeymap(COMMANDS, {}, isMac);
    assert.deepEqual(keymap.problems, []);
    assert.ok(keymap.byId.has('layout.split-right'));
    assert.ok(keymap.byId.has('session.next-attention'));
  }
});

test('the help sheet draws the rebound key', () => {
  const keymap = resolveKeymap(commands, {'layout.split-right': 'meta+alt+x'}, true);
  const out = render(html`
    <${HelpSheet} keymap=${keymap} isMac=${true} onClose=${() => {}} />
  `);
  assert.match(out, /Cmd\+Alt\+X/);
  assert.match(out, /Split right/);
  assert.match(out, /role="dialog"/);
});
