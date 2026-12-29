import {test} from 'node:test';
import assert from 'node:assert/strict';
import {ui} from '../_load.mjs';

const {branchName, tracking, counts, badgeText, gitError} = await ui('widgets/git/git-model.js');

const clean = {
  state: 'ok',
  branch: 'main',
  head: 'a'.repeat(40),
  detached: false,
  upstream: 'origin/main',
  ahead: 0,
  behind: 0,
  changed: 0,
  conflicts: 0,
  untracked: 0,
  stashes: 0,
};

test('a detached head is named by its short commit', () => {
  assert.equal(branchName(clean), 'main');
  assert.equal(branchName({...clean, branch: null, detached: true}), 'aaaaaaa');
});

test('tracking says how far the branch is from its upstream', () => {
  assert.equal(tracking(clean), 'Up to date with origin/main');
  assert.equal(tracking({...clean, ahead: 2, behind: 1}), '2 ahead, 1 behind origin/main');
  assert.equal(tracking({...clean, behind: 3}), '3 behind origin/main');
  assert.equal(tracking({...clean, upstream: null, ahead: null, behind: null}), 'No upstream');
  assert.equal(tracking({...clean, ahead: null, behind: null}), 'Upstream origin/main is gone');
  assert.equal(tracking({...clean, branch: null, detached: true}), 'Detached HEAD');
});

test('counts name what is uncommitted, else that it is clean', () => {
  assert.deepEqual(counts(clean), [{text: 'Clean', tone: 'done'}]);
  assert.deepEqual(counts({...clean, stashes: 1}), [{text: 'Clean', tone: 'done'}, {text: '1 stash'}]);
  assert.deepEqual(counts({...clean, changed: 3, conflicts: 1, untracked: 2, stashes: 2}), [
    {text: '1 conflicted', tone: 'bad'},
    {text: '3 changed'},
    {text: '2 untracked'},
    {text: '2 stashes'},
  ]);
});

test('the header badge counts uncommitted files', () => {
  assert.equal(badgeText(clean), null);
  assert.equal(badgeText({...clean, changed: 3, untracked: 2}), '5 uncommitted');
  assert.equal(badgeText({state: 'none'}), null);
});

test('a failed read says what the gateway said', () => {
  assert.equal(
    gitError({ok: false, status: 502, data: {error: 'git timed out'}}),
    'Could not read git status: git timed out',
  );
  assert.equal(gitError({ok: false, status: 500, data: null}), 'Could not read git status: 500');
});
