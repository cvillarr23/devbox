// The Git widget's view: the checkout's branch, what is uncommitted and its worktrees.
import {html} from '../../base/html.js';
import {Badge} from '../../base/badge.js';
import {Cmd} from '../../base/cmd.js';
import {Icon} from '../../base/icons.js';
import {safeUrl} from '../../base/safe-url.js';
import {Empty, ErrorRetry, Loading} from '../../base/states.js';
import {List, ListGroup, Row} from '../../containers/list.js';
import {branchName, tracking, counts} from './git-model.js';

const link = (url, label) =>
  safeUrl(url) &&
  html`
    <a class="dx-btn sm" href=${safeUrl(url)} target="_blank" rel="noopener noreferrer">
      <${Icon} n="ext" />
      ${label}
    </a>
  `;

function Head({data}) {
  const badges = html`
    <div class="tags">
      ${counts(data).map(
        (c) => html`
          <${Badge} key=${c.text} tone=${c.tone}>${c.text}<//>
        `,
      )}
    </div>
  `;
  const links =
    (data.repo_url || data.branch_url) &&
    html`
      <div class="tags">${link(data.repo_url, 'Open repository')}${link(data.branch_url, 'Open branch')}</div>
    `;
  const name = branchName(data);
  return html`
    <${Row}
      lead=${html`
        <${Icon} n="branch" />
      `}
      title=${
        name
          ? html`
              <${Cmd} text=${name} label=${data.branch ? 'Copy branch name' : 'Copy commit'} />
            `
          : 'No commits'
      }
      meta=${tracking(data)}
      detail=${html`
        ${badges}${links}
      `}
    />
  `;
}

function Worktree({tree}) {
  const flags = [
    tree.current && 'current',
    tree.bare && 'bare',
    tree.locked && 'locked',
    tree.prunable && 'prunable',
  ].filter(Boolean);
  return html`
    <${Row}
      lead=${html`
        <${Icon} n=${tree.current ? 'check' : 'branch'} />
      `}
      title=${tree.branch || (tree.bare ? 'bare repository' : 'detached ' + (tree.head || '').slice(0, 7))}
      meta=${html`
        <span>${tree.path}</span>
        ${flags.map(
          (f) => html`
            <${Badge} key=${f} tone=${f === 'current' ? 'accent' : undefined}>${f}<//>
          `,
        )}
      `}
    />
  `;
}

export function GitStatus({data, error, onRetry}) {
  if (!data)
    return error
      ? html`
          <${ErrorRetry} text=${error} onRetry=${onRetry} />
        `
      : html`
          <${Loading} />
        `;
  const failed =
    error &&
    html`
      <${ErrorRetry} text=${error} onRetry=${onRetry} />
    `;
  if (data.state !== 'ok')
    return html`
      ${failed}
      <${Empty} big title="Not a git checkout" hint=${data.cwd || 'No working directory'} />
    `;
  return html`
    ${failed}
    <${List}>
      <${Head} data=${data} />
      <${ListGroup} label="Worktrees">
        ${data.worktrees.map(
          (t) => html`
            <${Worktree} key=${t.path} tree=${t} />
          `,
        )}
      <//>
      ${
        data.more_worktrees > 0 &&
        html`
          <${Empty} title=${data.more_worktrees + ' more worktrees not shown'} />
        `
      }
    <//>
  `;
}
