import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {ui} from '../_load.mjs';

const {mascotArt, mascotSvg, MOVING_POSES} = await ui('app/mascot.js');
const {sessionIconSvg} = await ui('app/attention-feed-model.js');

const art = (pose, frame = 0) => mascotArt({pose, frame});

test('every pose draws differently, and an unknown state sleeps like idle', () => {
  const poses = [undefined, 'working', 'waiting', 'done', 'idle'];
  const drawn = [art(), art('working', 1), art('waiting'), art('done'), art('idle')];
  assert.equal(new Set(drawn).size, poses.length);
  assert.equal(art('unavailable'), art('idle'));
});

test('only working and waiting move between frames', () => {
  for (const pose of [undefined, 'working', 'waiting', 'done', 'idle']) {
    assert.equal(art(pose, 0) !== art(pose, 1), MOVING_POSES.has(pose), String(pose));
  }
  assert.match(art('working', 1), /translate\(0 1\)/);
  assert.doesNotMatch(art('waiting', 1), /translate/);
});

test('the hoodie takes a hex colour, and stays green without one', () => {
  assert.match(mascotArt({hoodie: '#336699'}), /#336699.*#668cb3/s);
  assert.equal(mascotArt({hoodie: ''}), mascotArt());
  assert.equal(mascotArt({hoodie: 'red"/><script>'}), mascotArt());
});

test('a session favicon badges its state, and others that need you only when it is not waiting', () => {
  const circles = (state, needs) => (sessionIconSvg({state, needs, frame: 0}).match(/<circle/g) || []).length;
  assert.equal(circles('working', 0), 0);
  assert.equal(circles('done', 0), 1);
  assert.equal(circles('done', 2), 2);
  assert.equal(circles('waiting', 2), 2, "the badge's two circles, and no dot");
});

test('the desktop icon source is the plain mark', () => {
  const file = new URL('../../../../desktop/app/icons/icon.svg', import.meta.url);
  const sized = mascotSvg().replace('<svg ', '<svg width="1024" height="1024" ');
  assert.equal(readFileSync(file, 'utf8'), sized + '\n');
});
