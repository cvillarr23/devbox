// The attention components: the reason on a card's name line, the step track, the labelled lifecycle
// strip, a level group's header and a PM's roll-up. Their model is ui/session/attention-model.js.
import {h} from 'preact';
import {html, cx} from './html.js';
import {Icon} from './icons.js';
import {Badge, Dot, PR} from './badge.js';
import {Tip} from './tip.js';
import {safeUrl} from './safe-url.js';
import * as A from '../session/attention-model.js';

// The default attention-reason (registry contract 1): {att, todo?: [done, total], prs?: [{repo, n, url}], now?: ms}.
// The icon in the level's colour, the PR ref as a link (it opens GitHub, not the card), the words and the age.
export function AttentionReason({att, todo, prs, now}) {
  if (!att) return null;
  const v = A.reasonView(att, {todo, prs, nowMs: now});
  const href = v.pr && safeUrl(v.pr.url);
  const ref =
    v.pr &&
    (href
      ? html`
          <a class="ref" href=${href} target="_blank" rel="noopener noreferrer">${v.pr.short}</a>
        `
      : html`
          <span class="ref">${v.pr.short}</span>
        `);
  const lead =
    v.lead &&
    html`
      <span class="why" aria-hidden="true">${v.lead}</span>
    `;
  const named =
    v.label &&
    html`
      <span class="dx-sr">${v.label}</span>
    `;
  return html`
    <span class=${cx('dx-reason', v.tone)}>
      <span class="dx-sr">${A.LEVEL_LABEL[att.level]}:${' '}</span>
      <${Icon} n=${v.icon} />
      ${named}${lead}${ref}${
        v.target &&
        html`
          <span class="ref">${v.target}</span>
        `
      }
      <span class="why">${v.text}</span>
      ${
        v.age &&
        html`
          <span class="age">${v.age}</span>
        `
      }
    </span>
  `;
}

const segStyle = (fill) => (fill == null ? undefined : {'--p': Math.round(fill * 100) + '%'});

// The default step-track (registry contract 1): {att, todo?: [done, total]}. One thin segment per workflow
// step: green done, amber where it needs you, blue filled by progress on the step in work. Each segment
// names itself in a Tip on hover, focus or tap. Nothing for a session with no workflow steps.
export function StepTrack({att, todo}) {
  const segments = att ? A.trackModel(att, todo) : [];
  if (!segments.length) return null;
  const edge = (i) => (i === 0 ? 'start' : i === segments.length - 1 ? 'end' : undefined);
  return html`
    <div class="dx-track" role="group" aria-label="Workflow steps">
      ${segments.map(
        (s, i) => html`
          <${Tip} key=${s.id} text=${s.tip} align=${edge(i)} class=${cx('seg', s.state)}>
            <span class="bar" style=${segStyle(s.fill)}></span>
          <//>
        `,
      )}
    </div>
  `;
}

const STATE_SR = {done: 'done', you: 'needs you', now: 'in work', todo: 'to do'};

// The labelled lifecycle strip, for the session page and the rail's current row: {att, prs?}. The steps
// with their counts, then one line per PR (the `PR` component) when there is more than one or LIST is set.
export function LifecycleStrip({att, prs = [], list}) {
  const strip = att && A.stripModel(att);
  if (!strip) return null;
  return html`
    <div class="dx-life">
      <div class="steps" role="list" aria-label=${`${strip.workflow} workflow`}>
        <span class="wf" aria-hidden="true">${strip.workflow}</span>
        ${strip.steps.map(
          (s) => html`
            <span key=${s.id} role="listitem" class=${cx('st', s.state)}>
              ${s.label}
              <span class="dx-sr">, ${STATE_SR[s.state] || s.state}</span>
            </span>
          `,
        )}
      </div>
      ${
        (list || prs.length > 1) &&
        prs.length > 0 &&
        html`
          <div class="prs">
            ${prs.map(
              (pr) => html`
                <${PR} key=${pr.repo + pr.n} pr=${pr} />
              `,
            )}
          </div>
        `
      }
    </div>
  `;
}

// A level group's header on home: {level, count, folded?, onToggle?, heading?: 2–6}. A button with
// aria-expanded when it folds; the dot is in the level's colour.
export function LevelHeader({level, count, folded, onToggle, heading = 2}) {
  const inner = html`
    <${Dot} tone=${A.levelTone(level) || 'quiet'} />
    <span class="lb">${A.LEVEL_LABEL[level] || level}</span>
    <span class="n">· ${count}</span>
  `;
  const body = onToggle
    ? html`
        <button type="button" class="tw" aria-expanded=${!folded} onClick=${onToggle}>
          ${inner}
          <${Icon} n=${folded ? 'right' : 'chev'} />
        </button>
      `
    : inner;
  return h('h' + heading, {class: cx('dx-lvl', level)}, body);
}

// A PM's roll-up as a badge: "3 need you · 1 unreaped", or "all on track". Nothing for a session with no children.
export function RollupBadge({rollup}) {
  const v = A.rollupView(rollup);
  return (
    v &&
    html`
      <${Badge} tone=${v.tone}>${v.text}<//>
    `
  );
}
