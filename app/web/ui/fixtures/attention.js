import {html} from '../base/html.js';
import {Tip} from '../base/tip.js';
import {Badge} from '../base/badge.js';
import {Button} from '../base/button.js';
import {AttentionReason, StepTrack, LifecycleStrip, LevelHeader, RollupBadge} from '../base/attention.js';
import {ATTENTION, NOW, HOSTILE} from './data.js';

const row = (...kids) => html`
  <div class="cat-row">${kids}</div>
`;
const col = (...kids) => html`
  <div class="cat-col" style=${{maxWidth: '360px'}}>${kids}</div>
`;
const PRS2 = [
  {repo: 'acme/web', n: 231, state: 'merged', title: 'Index schema v2', url: 'https://github.com/acme/web/pull/231'},
  {
    repo: 'acme/web',
    n: 233,
    state: 'open',
    checks: 'pass',
    title: 'Backfill job',
    url: 'https://github.com/acme/web/pull/233',
  },
];

export const tip = {
  name: 'Tip',
  note: 'An instant tooltip on hover, focus or tap; never the native title',
  states: {
    'on a segment': () =>
      row(html`
        <${Tip} text="review · needs you">
          <span
            style=${{display: 'inline-block', width: '40px', height: '6px', borderRadius: '3px', background: 'var(--waiting)'}}
          ></span>
        <//>
      `),
    'on a control': () =>
      row(html`
        <${Tip} control text="3 need you, 1 unreaped"><${Button} size="sm">pm-web<//><//>
      `),
    'below, on a badge': () =>
      row(html`
        <${Tip} side="bottom" text="Done 25 minutes ago; its PM has not killed it">
          <${Badge} tone="soon">unreaped<//>
        <//>
      `),
    'hostile text': () =>
      row(html`
        <${Tip} text=${HOSTILE + ' and a long tail that has to stop somewhere sensible'}>?<//>
      `),
  },
};

export const attentionReason = {
  name: 'Attention reason',
  note: "Overridable attention-reason: the reason on a card's name line, with the PR ref as a link",
  states: {
    'PR ready': () =>
      row(html`
        <${AttentionReason} att=${ATTENTION.prReady} prs=${PRS2} now=${NOW} />
      `),
    'CI red': () =>
      row(html`
        <${AttentionReason} att=${ATTENTION.ciRed} now=${NOW} />
      `),
    question: () =>
      row(html`
        <${AttentionReason} att=${ATTENTION.question} now=${NOW} />
      `),
    'plan to approve': () =>
      row(html`
        <${AttentionReason} att=${ATTENTION.plan} now=${NOW} />
      `),
    stalled: () =>
      row(html`
        <${AttentionReason} att=${ATTENTION.stalled} todo=${[3, 7]} now=${NOW} />
      `),
    unreaped: () =>
      row(html`
        <${AttentionReason} att=${ATTENTION.unreaped} now=${NOW} />
      `),
    'waiting on CI': () =>
      row(html`
        <${AttentionReason} att=${ATTENTION.ciWait} now=${NOW} />
      `),
    working: () =>
      row(html`
        <${AttentionReason} att=${ATTENTION.working} now=${NOW} />
      `),
    idle: () =>
      row(html`
        <${AttentionReason} att=${ATTENTION.idle} now=${NOW} />
      `),
    narrow: () => html`
      <div style=${{maxWidth: '120px', display: 'flex'}}>
        <${AttentionReason} att=${ATTENTION.stalled} todo=${[3, 7]} now=${NOW} />
      </div>
    `,
  },
};

export const stepTrack = {
  name: 'Step track',
  note: 'Overridable step-track: one segment per workflow step, in place of the todo bar on cards',
  states: {
    'review needs you': () =>
      col(html`
        <${StepTrack} att=${ATTENTION.prReady} />
      `),
    'several PRs': () =>
      col(html`
        <${StepTrack} att=${ATTENTION.severalPrs} />
      `),
    'CI red': () =>
      col(html`
        <${StepTrack} att=${ATTENTION.ciRed} />
      `),
    'plan in work, todo 3/7': () =>
      col(html`
        <${StepTrack} att=${ATTENTION.stalled} todo=${[3, 7]} />
      `),
    'all done': () =>
      col(html`
        <${StepTrack} att=${ATTENTION.unreaped} />
      `),
    spike: () =>
      col(html`
        <${StepTrack} att=${ATTENTION.spike} />
      `),
    pm: () =>
      col(html`
        <${StepTrack} att=${ATTENTION.pm} />
      `),
    'no workflow': () =>
      col(html`
        <${StepTrack} att=${ATTENTION.idle} />
      `),
  },
};

export const lifecycleStrip = {
  name: 'Lifecycle strip',
  note: "The labelled steps with counts, and a line per PR, on the session page and the rail's current row",
  states: {
    ticket: () =>
      col(html`
        <${LifecycleStrip} att=${ATTENTION.prReady} />
      `),
    'several PRs': () =>
      col(html`
        <${LifecycleStrip} att=${ATTENTION.severalPrs} prs=${PRS2} />
      `),
    spike: () =>
      col(html`
        <${LifecycleStrip} att=${ATTENTION.spike} />
      `),
    pm: () =>
      col(html`
        <${LifecycleStrip} att=${ATTENTION.pm} />
      `),
  },
};

export const levelHeader = {
  name: 'Level header and roll-up',
  note: "Home's group headers by level, and a PM's roll-up badge",
  states: {
    headers: () =>
      col(
        html`
          <${LevelHeader} level="needs" count=${4} onToggle=${() => {}} />
        `,
        html`
          <${LevelHeader} level="check" count=${2} onToggle=${() => {}} />
        `,
        html`
          <${LevelHeader} level="ontrack" count=${4} onToggle=${() => {}} />
        `,
        html`
          <${LevelHeader} level="idle" count=${2} folded onToggle=${() => {}} />
        `,
      ),
    'not foldable': () =>
      col(html`
        <${LevelHeader} level="needs" count=${1} />
      `),
    'roll-ups': () =>
      row(
        html`
          <${RollupBadge} rollup=${{needs: 3, check: 1, unreaped: 1}} />
        `,
        html`
          <${RollupBadge} rollup=${{needs: 0, check: 2, unreaped: 0}} />
        `,
        html`
          <${RollupBadge} rollup=${{needs: 0, check: 0, unreaped: 0}} />
        `,
      ),
  },
};
