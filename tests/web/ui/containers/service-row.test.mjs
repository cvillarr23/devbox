// The body of a ServiceRow has no padding of its own: the stylesheet pads each kind of child. A kind it
// misses renders against the box's edge.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';

const THEME_DIR = new URL('../../../../app/web/ui/theme/', import.meta.url);
const read = (name) => readFileSync(new URL(name, THEME_DIR), 'utf8');
// base.css's parts, in its import order: the order the gateway joins them in.
const CSS = [...read('base.css').matchAll(/^@import url\("([^"]+)"\);$/gm)]
  .map(([, name]) => read(name))
  .join('\n')
  .replace(/\/\*[\s\S]*?\*\//g, '');

// The declarations of every rule that lists exactly SELECTOR, later ones winning.
function declared(selector) {
  const rules = [...CSS.matchAll(/([^{}]+)\{([^{}]*)\}/g)].filter(([, list]) =>
    list.split(',').some((s) => s.trim() === selector),
  );
  return Object.fromEntries(
    rules
      .flatMap(([, , body]) => body.split(';'))
      .filter((d) => d.includes(':'))
      .map((d) => d.split(':').map((part) => part.trim())),
  );
}

test('a form in a service row is padded like the rest of the row, with a gap between fields', () => {
  const form = declared('.dx-service .sb > form');
  assert.equal(form.padding, declared('.dx-service .sb > div').padding);
  assert.equal(form.display, 'grid');
  assert.equal(form.gap, 'var(--s-3)');
});

test("rows in a service row's list are not indented a second time", () => {
  assert.equal(declared('.dx-service .sb .dx-list .dx-row')['padding-inline'], '0');
});

test('a segmented control draws its focus ring inside the box that clips it', () => {
  assert.equal(declared('.dx-seg button:focus-visible')['outline-offset'], '-2px');
});

test('the row styles its own name, summary and chevron, never a small button in its body', () => {
  const selectors = [...CSS.matchAll(/([^{}]+)\{/g)].flatMap(([, list]) => list.split(',').map((s) => s.trim()));
  const loose = selectors.filter((s) => /^\.dx-service(\.open)? \.(tx|nm|sm|tw)$/.test(s));
  assert.deepEqual(loose, []);
  assert.equal(declared('.dx-service > .sh .sm').color, 'var(--muted)');
});
