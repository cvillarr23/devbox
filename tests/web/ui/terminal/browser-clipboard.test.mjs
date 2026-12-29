import test from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const {bridge} = await ui('terminal/browser-clipboard.js');

// Minimal textarea: `value` is a prototype accessor, like a real HTMLTextAreaElement.
class Field {
  constructor() {
    this.v = '';
    this.events = [];
  }
  get value() {
    return this.v;
  }
  set value(x) {
    this.v = x;
  }
  dispatchEvent(e) {
    this.events.push({type: e.type, value: this.v});
  }
}
const win = {
  Event: class {
    constructor(type) {
      this.type = type;
    }
  },
};

function setup(initial = '') {
  const clip = {
    text: initial,
    writes: [],
    fail: false,
    async readText() {
      return this.text;
    },
    async writeText(t) {
      if (this.fail) throw new Error('not focused');
      this.text = t;
      this.writes.push(t);
    },
  };
  const field = new Field();
  return {clip, field, ...bridge(field, win, clip)};
}

test('the browser clipboard is sent to devbox as a change event', async () => {
  const {field, pull} = setup('from browser');
  await pull();
  assert.deepEqual(field.events, [{type: 'change', value: 'from browser'}]);
});

test('the same text is not sent twice', async () => {
  const {field, pull} = setup('once');
  await pull();
  await pull();
  assert.equal(field.events.length, 1);
});

test('devbox clipboard text is written to the browser clipboard without echoing back', async () => {
  const {clip, field, pull} = setup('old');
  field.value = 'from chrome';
  await new Promise(setImmediate);
  assert.deepEqual(clip.writes, ['from chrome']);
  await pull();
  assert.equal(field.events.length, 0);
});

test('a write refused while unfocused is retried on the next pull', async () => {
  const {clip, field, pull} = setup('');
  clip.fail = true;
  field.value = 'later';
  await new Promise(setImmediate);
  assert.deepEqual(clip.writes, []);
  clip.fail = false;
  await pull();
  assert.deepEqual(clip.writes, ['later']);
});

test('a denied read is ignored', async () => {
  const {clip, field, pull} = setup('x');
  clip.readText = async () => {
    throw new Error('denied');
  };
  await pull();
  assert.equal(field.events.length, 0);
});
