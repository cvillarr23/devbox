import {html, cx} from './html.js';
import {Icon} from './icons.js';
import {safeUrl} from './safe-url.js';

// tone: waiting | accent | done | bad | merged, or none for neutral. label is the badge's tooltip and
// accessible name, for a badge whose text is a short form of it; that text truncates when out of room.
export function Badge({tone, icon, children, title, label}) {
  return html`
    <span class=${cx('dx-badge', tone)} title=${label || title} role=${label && 'img'} aria-label=${label}>
      ${
        icon &&
        html`
          <${Icon} n=${icon} />
        `
      }${
        label
          ? html`
              <span class="tx">${children}</span>
            `
          : children
      }
    </span>
  `;
}

export function Dot({tone, pulse}) {
  return html`
    <span class=${cx('dx-dot', tone, pulse && 'pulse')} aria-hidden="true"></span>
  `;
}

const STATE = {
  waiting: ['waiting', 'flag', 'Needs you'],
  working: ['accent', 'pulse', 'Working'],
  idle: ['', 'clock', 'Idle'],
  done: ['done', 'check', 'Complete'],
  ended: ['', 'x', 'Ended'],
};

const waitedFor = (since, now) => {
  const s = Math.max(0, Math.floor(now - since));
  return s < 60
    ? 'under a minute'
    : s < 3600
      ? Math.floor(s / 60) + 'm'
      : Math.floor(s / 3600) + 'h ' + Math.floor((s % 3600) / 60) + 'm';
};

// A session whose agent handed its CI wait to devbox: {ref: 'acme/web#412' | 'acme/web@abc123', since: unix seconds}.
// A calm neutral pill with the PR or commit and the time waited; now (unix seconds) is the clock the caller re-renders with.
export function CiWaitBadge({ciWait, now = Date.now() / 1000}) {
  if (!ciWait || !ciWait.ref) return null;
  const waited = typeof ciWait.since === 'number' ? waitedFor(ciWait.since, now) : '';
  const short = ciWait.ref.split('/').pop();
  return html`
    <${Badge} tone="" icon="clock" title=${`Waiting on CI for ${ciWait.ref}${waited ? ' for ' + waited : ''}`}>
      ${'Waiting on CI · ' + short}${
        waited &&
        html`
          ${' '}· ${waited}
        `
      }
    <//>
  `;
}

// The default status-badge (registry contract 1): {state: waiting|working|idle|done|ended}. Optional
// (additive) ciWait, as CiWaitBadge takes it, replaces an idle or working state with "waiting on CI";
// a state that needs the user or is finished still shows as it is.
export function StatusBadge({state, ciWait, now}) {
  if (ciWait && (state === 'idle' || state === 'working'))
    return html`
      <${CiWaitBadge} ciWait=${ciWait} now=${now} />
    `;
  const [tone, icon, label] = STATE[state] || STATE.idle;
  return html`
    <${Badge} tone=${tone} icon=${icon}>${label}<//>
  `;
}

const CONTEXT_TONE = {warn: 'waiting', high: 'bad'};
const money = (n) => (n < 0.01 ? '<$0.01' : '$' + n.toFixed(2));

// How full a session's context is once it gets costly: {level: warn|high, pct, turnCost?}. Nothing below the warning level.
// turnCost is the least a further turn costs (the context read from a warm cache), in USD.
// A session whose agent or command sits in an uninterruptible kernel wait, which ignores signals: {state, command?}.
export function StuckBadge({stuck}) {
  if (!stuck) return null;
  const title =
    'In an uninterruptible wait (' +
    stuck.state +
    ')' +
    (stuck.command ? ': ' + stuck.command : '') +
    '. Free the mount or device it waits on.';
  return html`
    <${Badge} tone="bad" icon="alert" title=${title}>stuck<//>
  `;
}

export function ContextBadge({context}) {
  if (!context || !CONTEXT_TONE[context.level]) return null;
  const cost = typeof context.turnCost === 'number' ? money(context.turnCost) : null;
  const title =
    `Context is ${context.pct}% of the window` +
    (cost ? `; every further turn costs at least ${cost}` : '') +
    (context.level === 'high' ? '. Hand off to a new session.' : '. Consider handing off to a new session.');
  return html`
    <${Badge} tone=${CONTEXT_TONE[context.level]} icon="alert" title=${title}>
      ${context.pct}%${cost && ` · ${cost}/turn`}
    <//>
  `;
}

const PR_ICON = {open: 'pr', draft: 'prdraft', merged: 'merged', closed: 'prclosed'};
const PR_TONE = {open: 'done', draft: '', merged: 'merged', closed: 'bad'};
const CHECK_ICON = {pass: 'check', fail: 'x', pending: 'circle'};

// "web#412" from {repo: 'acme/web', n: 412}.
export const prRef = (pr) =>
  `${String(pr.repo || '')
    .split('/')
    .pop()}#${pr.n}`;

// One PR line, for a card's PR block: state icon in GitHub's colours, ref, title, checks.
// pr: {repo, n, state: open|draft|merged|closed, title?, checks?: pass|fail|pending, url?}.
export function PR({pr, noTitle}) {
  return html`
    <a
      class=${cx('dx-pr', pr.state)}
      href=${safeUrl(pr.url) || undefined}
      target="_blank"
      rel="noopener noreferrer"
      title=${`${pr.repo}#${pr.n} · ${pr.state}`}
    >
      <span class="st">
        <${Icon} n=${PR_ICON[pr.state] || 'pr'} />
        <span class="dx-sr">${pr.state}</span>
      </span>
      <span class="ref">${prRef(pr)}</span>
      ${
        !noTitle &&
        pr.title &&
        html`
          <span class="tt">${pr.title}</span>
        `
      }
      ${
        pr.checks &&
        html`
          <span class=${cx('ck', pr.checks)} title=${'checks ' + pr.checks}>
            <${Icon} n=${CHECK_ICON[pr.checks]} size="14px" />
          </span>
        `
      }
    </a>
  `;
}

const REVIEW = {
  in_review: 'in review',
  changes_requested: 'changes requested',
  approved: 'approved',
  merge_ready: 'ready to merge',
};

// The pill's tooltip: ref, state, review and the failing checks by name.
const prTitle = (pr) =>
  [
    `${pr.repo}#${pr.n}`,
    pr.state,
    REVIEW[pr.review],
    pr.checks === 'fail' && 'checks failed',
    pr.failed && pr.failed.length && 'failing: ' + pr.failed.join(', '),
  ]
    .filter(Boolean)
    .join(' · ');

// The default pr-badge (registry contract 1): {pr} as above, as a pill for tight places. Optional
// (additive) fields: review (in_review | changes_requested | approved | merge_ready) shows after the
// ref; failed (check names) goes in the tooltip, and failing checks turn an open PR's pill red.
// The state is in the text for screen readers, since the badge shows it by colour and icon.
export function PRBadge({pr}) {
  const tone = pr.state === 'open' && pr.checks === 'fail' ? 'bad' : PR_TONE[pr.state];
  return html`
    <${Badge} tone=${tone} icon=${PR_ICON[pr.state] || 'pr'} title=${prTitle(pr)}>
      ${prRef(pr)}
      <span class="dx-sr">${' '}${pr.state}${pr.checks === 'fail' ? ', checks failed' : ''}</span>
      ${
        REVIEW[pr.review] &&
        html`
          <span class="rv">${REVIEW[pr.review]}</span>
        `
      }
    <//>
  `;
}

// A GitHub issue or Jira key: wi = {kind: github|jira, ref, url?}; title replaces the "GitHub issue" tooltip.
export function WorkItem({wi, title}) {
  const jira = wi.kind === 'jira';
  return html`
    <a
      class="dx-wi"
      href=${safeUrl(wi.url) || undefined}
      target="_blank"
      rel="noopener noreferrer"
      title=${title || (jira ? 'Jira issue' : 'GitHub issue')}
    >
      <${Icon} n=${jira ? 'jira' : 'issue'} />
      ${wi.ref}
    </a>
  `;
}

// The kind label that starts a row's meta line (check, do, decide, fix, pr, ...).
export function Kind({k, children}) {
  return html`
    <span class=${cx('dx-kind', 'k-' + k)}>${children || k}</span>
  `;
}

// A time or age, always in a row's trail.
export function Time({t}) {
  return html`
    <span class="dx-time">${t}</span>
  `;
}
