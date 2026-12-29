import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui, vendor} from '../_load.mjs';

const {render} = await vendor('preact/render-to-string.module.js');
const {h} = await import('preact');
const {ExternalLinks} = await ui('index.js');

test('links open in a new tab and anything but http(s) is dropped', () => {
  const out = render(
    h(ExternalLinks, {
      label: 'Observability',
      links: [
        {label: 'Grafana', url: 'https://g.example.com/'},
        {label: 'Bad', url: 'javascript:alert(1)'},
      ],
    }),
  );
  assert.match(out, /aria-label="Observability"/);
  assert.match(out, /href="https:\/\/g\.example\.com\/"[^>]*target="_blank"[^>]*rel="noopener noreferrer"/);
  assert.doesNotMatch(out, /Bad|javascript/);
});

test('with no usable link there is nothing at all', () => {
  assert.equal(render(h(ExternalLinks, {links: []})), '');
  assert.equal(render(h(ExternalLinks, {})), '');
  assert.equal(render(h(ExternalLinks, {links: [{label: 'Bad', url: 'data:,x'}]})), '');
});
