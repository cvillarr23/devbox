import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui, vendor} from '../_load.mjs';

const {render} = await vendor('preact/render-to-string.module.js');
const {h} = await import('preact');
const {Splitter} = await ui('containers/splitter.js');
const {RailRow} = await ui('containers/rail.js');

test('a splitter is a named, focusable vertical separator with its width as the value', () => {
  const out = render(h(Splitter, {label: 'Resize widgets', controls: 'sidebar', value: 340.6, min: 280, max: 720}));
  for (const attr of [
    'role="separator"',
    'aria-orientation="vertical"',
    'aria-label="Resize widgets"',
    'aria-controls="sidebar"',
    'aria-valuenow="341"',
    'aria-valuemin="280"',
    'aria-valuemax="720"',
    'tabindex="0"',
  ])
    assert.ok(out.includes(attr), attr);
});

test("a handled key is the splitter's and commits; any other key passes through", () => {
  const seen = [];
  const vnode = Splitter({
    label: 'Resize rail',
    value: 290,
    min: 220,
    max: 480,
    onKey: (k) => k === 'ArrowLeft',
    onCommit: (how) => seen.push(how),
  });
  const press = (key) => {
    let prevented = false;
    vnode.props.onKeyDown({
      key,
      preventDefault: () => {
        prevented = true;
      },
    });
    return prevented;
  };
  assert.equal(press('ArrowLeft'), true);
  assert.equal(press('a'), false);
  assert.deepEqual(seen, ['key']);
});

test('a rail row as a dot keeps its title for screen readers, its state and its count', () => {
  const out = render(
    h(RailRow, {
      dots: true,
      title: 'Fix login',
      lead: h('i', null, 'needs you'),
      count: h('b', null, '3'),
      current: true,
      onClick: () => {},
    }),
  );
  assert.match(out, /^<button type="button" class="dx-rr dots current" aria-current="true" title="Fix login">/);
  assert.match(
    out,
    /<span class="dx-sr">Fix login<\/span><span class="lead"><i>needs you<\/i><\/span><span class="ct"><b>3<\/b><\/span>/,
  );
});

test('a horizontal splitter says so and drags by the height', () => {
  const at = [];
  const vnode = Splitter({label: 'Resize panes', orientation: 'horizontal', value: 50, onDrag: (y) => at.push(y)});
  assert.equal(vnode.props['aria-orientation'], 'horizontal');
  vnode.props.onPointerMove({currentTarget: {hasPointerCapture: () => true}, pointerId: 1, clientX: 3, clientY: 7});
  assert.deepEqual(at, [7]);
});
