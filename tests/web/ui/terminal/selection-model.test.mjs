import test from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const {selectedText} = await ui('terminal/selection-model.js');
const {attachCopy} = await ui('terminal/terminal-copy.js');

/** A minimal xterm BufferLine over the characters of TEXT. */
class Line {
  constructor(text, wrapped = false) {
    this.chars = [...text];
    this.isWrapped = wrapped;
  }
  getCell(x) {
    const ch = this.chars[x] ?? ' ';
    return {getChars: () => ch, getWidth: () => 1};
  }
  translateToString(trimRight, start = 0, end = this.chars.length) {
    const text = this.chars.slice(start, end).join('');
    return trimRight ? text.trimEnd() : text;
  }
}

function terminal(lines, start, end) {
  const raw = [];
  for (let y = start.y; y <= end.y; y++) {
    const line = lines[y];
    const sx = y === start.y ? start.x : 0;
    const ex = y === end.y ? end.x : line.chars.length;
    raw.push(line.translateToString(true, sx, ex));
  }
  const term = {
    cols: lines[0].chars.length,
    buffer: {active: {getLine: (y) => lines[y]}},
    getSelection: () => raw.join('\n'),
    getSelectionPosition: () => ({start, end}),
  };
  return term;
}

test('a soft-wrapped line drawn by Zellij copies as one line', () => {
  const lines = [new Line('12345678901234567890'), new Line('ABCDE             ')];
  const term = terminal(lines, {x: 0, y: 0}, {x: 5, y: 1});
  assert.equal(selectedText(term), '12345678901234567890ABCDE');
});

test('a hard newline between short lines stays', () => {
  const lines = [new Line('echo hi             '), new Line('output              ')];
  const term = terminal(lines, {x: 0, y: 0}, {x: 6, y: 1});
  assert.equal(selectedText(term), 'echo hi\noutput');
});

test('wrapped lines in a split pane join at the frame border, and short lines keep the newline', () => {
  const full = '│12345678││        │';
  const next = '│ABCDEFGH││        │';
  const short = '│short   ││        │';
  const joined = terminal([new Line(full), new Line(next)], {x: 1, y: 0}, {x: 9, y: 1});
  assert.equal(selectedText(joined), '12345678ABCDEFGH');
  const separate = terminal([new Line(short), new Line(next)], {x: 1, y: 0}, {x: 9, y: 1});
  assert.equal(selectedText(separate), 'short\nABCDEFGH');
});

test('xterm.js wrapped rows stay joined', () => {
  const lines = [new Line('1234567890          '), new Line('ABCDE               ', true)];
  const term = terminal(lines, {x: 0, y: 0}, {x: 5, y: 1});
  assert.equal(selectedText(term), '1234567890ABCDE');
});

test('copying a selection replaces xterm.js raw newlines before the copy event reaches it', () => {
  const lines = [new Line('12345678901234567890'), new Line('ABCDE               ')];
  const term = terminal(lines, {x: 0, y: 0}, {x: 5, y: 1});
  term.hasSelection = () => true;
  const listeners = [];
  const win = {addEventListener: (type, fn, capture) => listeners.push({type, fn, capture})};
  attachCopy(term, win);
  assert.equal(listeners.length, 1);
  assert.equal(listeners[0].type, 'copy');
  assert.equal(listeners[0].capture, true);

  let copied = null;
  const event = {
    clipboardData: {setData: (type, text) => (copied = {type, text})},
    preventDefault() {
      this.defaultPrevented = true;
    },
    stopImmediatePropagation() {
      this.stopped = true;
    },
  };
  listeners[0].fn(event);
  assert.deepEqual(copied, {type: 'text/plain', text: '12345678901234567890ABCDE'});
  assert.equal(event.defaultPrevented, true);
  assert.equal(event.stopped, true);
});
