import {html} from '../base/html.js';
import {GitStatus} from '../widgets/git/git.js';
import {HOSTILE} from './data.js';

const HEAD = '4f1c9a2e7b0d4c6a8e2f1b3d5a7c9e0f2b4d6a8c';
const tree = (path, branch, extra = {}) => ({
  path,
  branch,
  head: HEAD,
  current: false,
  bare: false,
  detached: !branch,
  locked: false,
  prunable: false,
  ...extra,
});
const state = (extra = {}) => ({
  state: 'ok',
  cwd: '/work/web',
  root: '/work/web',
  head: HEAD,
  branch: 'feat/search',
  detached: false,
  upstream: 'origin/feat/search',
  ahead: 0,
  behind: 0,
  changed: 0,
  conflicts: 0,
  untracked: 0,
  stashes: 0,
  more_worktrees: 0,
  repo_url: 'https://github.com/acme/web',
  branch_url: 'https://github.com/acme/web/tree/feat/search',
  worktrees: [tree('/work/web', 'feat/search', {current: true})],
  ...extra,
});
const noop = () => {};
const box = (props) => html`
  <div class="dx-section"><${GitStatus} onRetry=${noop} ...${props} /></div>
`;

export const git = {
  name: 'Git',
  note: 'The branch and its distance from upstream, what is uncommitted, and the worktrees; links only for a GitHub origin',
  states: {
    clean: () => box({data: state()}),
    dirty: () =>
      box({
        data: state({
          ahead: 2,
          behind: 1,
          changed: 3,
          conflicts: 1,
          untracked: 2,
          stashes: 2,
          worktrees: [
            tree('/work/web', 'feat/search', {current: true}),
            tree('/work/web-hotfix', 'main', {locked: true}),
            tree('/work/web-old', null, {prunable: true}),
          ],
        }),
      }),
    detached: () =>
      box({data: state({branch: null, detached: true, upstream: null, ahead: null, behind: null, branch_url: null})}),
    'no upstream': () =>
      box({data: state({upstream: null, ahead: null, behind: null, repo_url: null, branch_url: null})}),
    'long names': () =>
      box({
        data: state({
          branch: 'feat/' + 'a-very-long-branch-name-'.repeat(5),
          more_worktrees: 12,
          worktrees: [
            tree('/work/' + 'deeply-nested-folder/'.repeat(6) + 'web', 'feat/' + 'long-'.repeat(30), {current: true}),
          ],
        }),
      }),
    'not a checkout': () => box({data: {state: 'none', cwd: '/work'}}),
    loading: () => box({data: null}),
    error: () => box({data: null, error: 'Could not read git status: target offline'}),
    stale: () => box({data: state(), error: 'Could not read git status: git timed out'}),
    hostile: () =>
      box({
        data: state({
          branch: HOSTILE,
          repo_url: 'javascript:alert(1)',
          branch_url: 'data:text/html,x',
          worktrees: [tree(HOSTILE, HOSTILE)],
        }),
      }),
  },
};
