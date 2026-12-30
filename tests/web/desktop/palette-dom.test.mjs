// The palette's DOM behavior: it closes before running a pick, and moves the selection only on mouse movement.
import assert from 'node:assert/strict';
import test from 'node:test';
import {ui} from '../ui/_load.mjs';
import {installDom} from '../pages/_dom.mjs';

const {html} = await ui('base/html.js');
const {options, render} = await import('preact');
const {CommandPalette} = await import(new URL('../../../desktop/app/ui/palette/palette.js', import.meta.url).href);
options.requestAnimationFrame = (flush) => setImmediate(flush);
const settled = async () => {
  for (let turn = 0; turn < 4; turn++) await new Promise((resolve) => setImmediate(resolve));
};
const commands = [
  {id: 'a', title: 'Alpha', group: 'Test', keywords: []},
  {id: 'b', title: 'Beta', group: 'Test', keywords: []},
];

test('a palette pick closes the overlay before running the command', async () => {
  const root = installDom('https://devbox.example.com/', 'app');
  const log = [];
  render(
    html`
      <${CommandPalette}
        commands=${commands}
        sessions=${[]}
        onRun=${(id) => log.push(`run:${id}`)}
        onPickSession=${() => {}}
        onClose=${() => log.push('close')}
        isMac=${true}
        keymap=${{byId: new Map()}}
      />
    `,
    root,
  );
  await settled();
  const input = root.all((element) => element.localName === 'input')[0];
  const onKeyDown = input.listeners.KeyDown || input.listeners.keydown;
  onKeyDown.call(input, {type: 'KeyDown', key: 'Enter', preventDefault() {}});
  assert.deepEqual(log, ['close']);
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.deepEqual(log, ['close', 'run:a']);
  render(null, root);
});

test('moving the mouse over an option selects it, while entering does not', async () => {
  const root = installDom('https://devbox.example.com/', 'app');
  render(
    html`
      <${CommandPalette}
        commands=${commands}
        sessions=${[]}
        onRun=${() => {}}
        onPickSession=${() => {}}
        onClose=${() => {}}
        isMac=${true}
        keymap=${{byId: new Map()}}
      />
    `,
    root,
  );
  await settled();
  const items = root.all((element) => element.localName === 'li');
  assert.equal(items[1].listeners.MouseEnter || items[1].listeners.mouseenter, undefined);
  const onMouseMove = items[1].listeners.MouseMove || items[1].listeners.mousemove;
  assert.equal(typeof onMouseMove, 'function');
  onMouseMove.call(items[1], {type: 'MouseMove'});
  await settled();
  const updated = root.all((element) => element.localName === 'li');
  assert.match(updated[1].getAttribute('class'), /selected/);
  render(null, root);
});
