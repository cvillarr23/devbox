import {test} from 'node:test';
import assert from 'node:assert/strict';
import {terminalTheme, contrast} from '../../../../app/web/ui/theme/terminal-theme.js';

const ANSI = ['black', 'red', 'green', 'yellow', 'blue', 'magenta', 'cyan', 'white'].flatMap((n) => [
  n,
  'bright' + n[0].toUpperCase() + n.slice(1),
]);
// Black on a black terminal is the one colour that cannot be legible; programs use it for dim text on their own backgrounds.
const READABLE = ANSI.filter((n) => n !== 'black');

for (const [theme, bg, fg, min] of [
  ['normal', '#111315', '#d3d7dc', 4.5],
  ['normal', '#0b0c0e', '#d3d7dc', 4.5],
  ['hc', '#000000', '#ffffff', 7],
]) {
  test(`${theme} palette on ${bg} is readable (>= ${min}:1)`, () => {
    const t = terminalTheme(theme, bg, fg);
    assert.ok(contrast(t.foreground, t.background) >= min);
    for (const n of READABLE)
      assert.ok(contrast(t[n], bg) >= min, `${n} ${t[n]} is ${contrast(t[n], bg).toFixed(2)}:1`);
  });
}

test('background, foreground and cursor come from the tokens', () => {
  const t = terminalTheme('normal', '#010203', '#fafbfc');
  assert.deepEqual(
    [t.background, t.foreground, t.cursor, t.cursorAccent],
    ['#010203', '#fafbfc', '#fafbfc', '#010203'],
  );
});

test('high contrast has its own palette', () => {
  assert.notEqual(terminalTheme('hc', '#000', '#fff').yellow, terminalTheme('normal', '#000', '#fff').yellow);
});
