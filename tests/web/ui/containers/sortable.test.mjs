import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui, vendor} from '../_load.mjs';

const {render} = await vendor('preact/render-to-string.module.js');
const {h} = await import('preact');
const {SortableList, dropIndex, preview} = await ui('containers/sortable.js');

test('a dragged row passes each row whose middle the pointer crosses, and no further', () => {
  const mids = [10, 30, 50, 70];
  assert.equal(dropIndex(mids, 25, 2), 1);
  assert.equal(dropIndex(mids, 5, 2), 0);
  assert.equal(dropIndex(mids, 45, 2), 2);
  assert.equal(dropIndex(mids, 75, 0), 3);
  assert.equal(dropIndex(mids, 55, 0), 2);
});

test('the preview moves one item and leaves the list it was given alone', () => {
  const items = ['a', 'b', 'c'];
  assert.deepEqual(preview(items, 0, 2), ['b', 'c', 'a']);
  assert.deepEqual(items, ['a', 'b', 'c']);
});

test('each handle names its row and position, and the list names itself', () => {
  const out = render(
    h(SortableList, {
      label: 'Widget order',
      items: [
        {id: 'a', name: 'Alpha'},
        {id: 'b', name: 'Beta'},
      ],
      onMove() {},
      render: (i) => i.name,
    }),
  );
  assert.match(out, /<ol class aria-label="Widget order"><li data-id="a"/);
  assert.match(out, /aria-label="Move Alpha, position 1 of 2" aria-describedby="dx-sort-widget-order-how"/);
  assert.match(out, /aria-label="Move Beta down" title="Move Beta down" disabled/);
});
