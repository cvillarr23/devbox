// Renders every catalog fixture to HTML and compares it with __snapshots__/<component>.html.
// UPDATE_SNAPSHOTS=1 node --test tests/web/ui/ accepts a change. This catches structural changes,
// lost ARIA attributes and escaping regressions without a DOM or a browser.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {existsSync, mkdirSync, readFileSync, writeFileSync} from 'node:fs';
import {ui, vendor} from './_load.mjs';

const {render} = await vendor('preact/render-to-string.module.js');
const {h} = await import('preact');
const {FIXTURES} = await ui('fixtures/index.js');

const DIR = new URL('./__snapshots__/', import.meta.url);
const UPDATE = process.env.UPDATE_SNAPSHOTS === '1';

const renderState = (fn) => render(h(() => fn()));
const snapshot = (states) =>
  Object.entries(states)
    .map(([name, fn]) => `<!-- ${name} -->\n${renderState(fn)}\n`)
    .join('\n');

for (const [key, fixture] of Object.entries(FIXTURES)) {
  test(`${fixture.name} matches its snapshot`, () => {
    const file = new URL(`${key}.html`, DIR);
    const actual = snapshot(fixture.states);
    if (UPDATE) {
      mkdirSync(DIR, {recursive: true});
      writeFileSync(file, actual);
      return;
    }
    assert.ok(
      existsSync(file),
      `no snapshot for ${key}; run UPDATE_SNAPSHOTS=1 node --test tests/web/ui/ and commit it`,
    );
    assert.equal(actual, readFileSync(file, 'utf8'), `${key} changed; run with UPDATE_SNAPSHOTS=1 if that is intended`);
  });
}

// The on* attributes of every tag, reading quoted values whole: escaped text in an aria-label may
// say "onerror=" and is inert, while a real handler on a tag is not.
const VALUE = '(?:=(?:"[^"]*"|[^\\s>"]*))?';
const TAG = new RegExp('<[a-zA-Z][\\w-]*((?:\\s+[^\\s=>"/]+' + VALUE + ')*)\\s*/?>', 'g');
const ATTR = new RegExp('\\s([^\\s=>"]+)' + VALUE, 'g');
const handlerAttributes = (html) =>
  [...html.matchAll(TAG)].flatMap((m) => [...m[1].matchAll(ATTR)].map((a) => a[1])).filter((n) => /^on/i.test(n));

test('every fixture state renders untrusted text as text', () => {
  for (const [key, fixture] of Object.entries(FIXTURES)) {
    for (const [name, fn] of Object.entries(fixture.states)) {
      const out = renderState(fn);
      assert.doesNotMatch(out, /<(img|script)\b/i, `${key} / ${name} rendered markup from text`);
      assert.deepEqual(handlerAttributes(out), [], `${key} / ${name} rendered an inline handler`);
      // A same-page fragment (#category/card) and a preview's stable path have no scheme, so neither can
      // carry javascript: or data:, and nor can "/", the top bar's way home.
      assert.doesNotMatch(
        out,
        /href="(?!https?:|\/"|#[\w/-]*"|\/preview\/[\w-]+\/\d+")/i,
        `${key} / ${name} rendered a non-http(s) link`,
      );
    }
  }
});

test('Markdown keeps http(s) links and drops every other scheme', async () => {
  const {Markdown} = await ui('base/markdown.js');
  const out = render(
    h(Markdown, {
      src: '[a](https://example.com/x) [b](javascript:alert(1)) [c](data:text/html,x) [d](HTTP://EXAMPLE.COM)',
    }),
  );
  assert.match(out, /href="https:\/\/example.com\/x"/);
  assert.match(out, /href="HTTP:\/\/EXAMPLE.COM"/);
  assert.equal((out.match(/<a /g) || []).length, 2);
});

test('Markdown task boxes are live only when the caller can save a tick', async () => {
  const {Markdown} = await ui('base/markdown.js');
  assert.match(render(h(Markdown, {src: '- [ ] a'})), /disabled/);
  assert.doesNotMatch(render(h(Markdown, {src: '- [ ] a', onToggleTask() {}})), /disabled/);
});
