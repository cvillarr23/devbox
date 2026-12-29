import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const {parseMarkdown, setTask} = await ui('base/markdown-model.js');

test('markdown keeps no raw HTML and only http(s) links', () => {
  const blocks = parseMarkdown(
    '# Title\n\n<script>alert(1)</script> and **bold** `code`\n\n- one\n- [ok](https://e.com) [bad](javascript:alert(1))\n\n```\n<b>x</b>\n```',
  );
  assert.equal(blocks[0].t, 'h');
  const para = blocks[1].inline;
  assert.equal(para[0].t, 'text');
  assert.match(para[0].text, /<script>/, 'HTML stays text');
  assert.ok(para.some((i) => i.t === 'strong'));
  const items = blocks[2].items;
  assert.equal(items[1][0].t, 'link');
  assert.equal(items[1][0].href, 'https://e.com');
  assert.ok(
    items[1].every((i) => i.t !== 'link' || i.href.startsWith('https://')),
    'the javascript: link became text',
  );
  assert.equal(blocks[3].t, 'pre');
  assert.equal(blocks[3].text, '<b>x</b>');
});

test('markdown: HTML and unsafe links in headings, tables and tasks stay text', () => {
  const b = parseMarkdown(
    '## <img src=x onerror=1>\n\n- [ ] [bad](javascript:1) <b>x</b>\n\n| <i>h</i> | [ok](http://e.com) |\n|:--|--:|\n| [bad](data:x) | `c` |',
  );
  assert.match(b[0].inline[0].text, /<img/);
  assert.equal(b[1].items[0][0].t, 'text');
  assert.ok(b[1].items[0].every((i) => i.t !== 'link'));
  assert.equal(b[2].t, 'table');
  assert.match(b[2].head[0][0].text, /<i>/);
  assert.equal(b[2].head[1][0].href, 'http://e.com');
  assert.ok(b[2].rows[0][0].every((i) => i.t !== 'link'));
  assert.equal(b[2].rows[0][1][0].t, 'code');
});

test('markdown: task lists, plain lists, rules and a pipe without a rule row', () => {
  const b = parseMarkdown('- [ ] a\n- [x] b\n- [X] c\n- plain\n- [] not a task\n\n---\n\na | b\nno table');
  const l = b[0];
  assert.deepEqual(
    l.tasks.map((t) => t && t.checked),
    [false, true, true, null, null],
  );
  assert.deepEqual(l.tasks[1], {checked: true, line: 1, label: 'b'});
  assert.equal(b[1].t, 'hr');
  assert.equal(b[2].t, 'p');
});

test('markdown: code blocks keep their text and ordered lists stay ordered', () => {
  const b = parseMarkdown('1. one\n2) two\n\n```sh\necho "<hi>" # `x`\n  indented\n```\n```\nunclosed');
  assert.equal(b[0].ordered, true);
  assert.equal(b[0].items.length, 2);
  assert.equal(b[1].text, 'echo "<hi>" # `x`\n  indented');
  assert.equal(b[2].text, 'unclosed');
});

test('ticking a box changes only that line, and survives an appended or moved file', () => {
  const src = '# N\n- [ ] one\n- [ ] two\n';
  assert.equal(setTask(src, 2, 'two', true), '# N\n- [ ] one\n- [x] two\n');
  assert.equal(setTask('- [x] a\r\n- [ ] b\r\n', 1, 'b', true), '- [x] a\r\n- [x] b\r\n');
  assert.equal(setTask(src, 1, 'one', false), src, 'unticking an unticked box is a no-op');
  const raced = src + '- [ ] agent line\nnotes from an agent\n';
  assert.equal(setTask(raced, 2, 'two', true), '# N\n- [ ] one\n- [x] two\n- [ ] agent line\nnotes from an agent\n');
  const moved = 'agent note\n\n' + src;
  assert.equal(setTask(moved, 2, 'two', true), 'agent note\n\n# N\n- [ ] one\n- [x] two\n');
  assert.equal(setTask('# N\n- [ ] one\n', 2, 'two', true), null, 'a task an agent removed is not recreated');
});

test('a task-looking line in a code block is not ticked in its place', () => {
  const src = '- [ ] one\n```\n- [ ] two\n```\n';
  assert.equal(setTask(src, 0, 'two', true), null, 'only the example is left, so the task is gone');
  assert.equal(setTask('- [ ] two\n```\n- [ ] two\n```\n', 3, 'two', true), '- [x] two\n```\n- [ ] two\n```\n');
});
