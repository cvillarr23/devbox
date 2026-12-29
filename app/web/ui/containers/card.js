import {html, cx} from '../base/html.js';
import {Badge, ContextBadge, StuckBadge, PR, WorkItem} from '../base/badge.js';
import {get} from '../widgets/registry.js';
import {Progress} from '../base/progress.js';
import {safeUrl} from '../base/safe-url.js';
import {badgeFor} from '../session/attention-model.js';

// A plain card. tone="waiting" gives the amber border used for anything waiting on the user.
export function Card({tone, title, right, children, footer}) {
  return html`
    <div class=${cx('dx-card', tone)}>
      ${
        (title || right) &&
        html`
          <div class="hd">
            <div class="title">${title}</div>
            ${right}
          </div>
        `
      }
      ${children}${
        footer &&
        html`
          <div class="foot">
            <span class="sp"></span>
            ${footer}
          </div>
        `
      }
    </div>
  `;
}

function SessionIds({session}) {
  return html`
    <div class="ids">
      <span class="nm">${session.name}</span>
      ${
        session.wi &&
        html`
          <${WorkItem} wi=${session.wi} />
        `
      }${
        session.age &&
        html`
          <span>${session.age} ago</span>
        `
      }
    </div>
  `;
}

// `blocked` is true (one blocked step) or the number of blocked steps.
const blockers = (session) => (session.blocked === true ? 1 : Number(session.blocked) || 0);

function notes(session) {
  if (!session.needs && !session.blocked && !session.context && !session.stuck) return null;
  return html`
    <div class="foot">
      <${StuckBadge} stuck=${session.stuck} />
      <${ContextBadge} context=${session.context} />
      ${
        session.needs
          ? html`
              <${Badge} tone="waiting" icon="flag">${session.needs} need you<//>
            `
          : null
      }${
        session.blocked
          ? html`
              <${Badge} tone="bad" icon="alert">
                ${blockers(session)} ${blockers(session) === 1 ? 'blocker' : 'blockers'}
              <//>
            `
          : null
      }
    </div>
  `;
}

// The model a session runs on as one small badge, then a provider or Codex session's usage ("92k / 1M · $0.41").
function ModelLine({model, usage}) {
  if (!model && !usage) return null;
  return html`
    <div class="foot prov">
      ${
        model &&
        html`
          <${Badge} icon="cpu" label=${model.id + ' on ' + model.via}>${model.short}<//>
        `
      }${
        usage &&
        html`
          <span>${usage}</span>
        `
      }
    </div>
  `;
}

const usageOf = (session) => (session.provider ? session.provider.usage : session.usage);

const viewUrl = (name) => safeUrl('/view/' + encodeURIComponent(name));

// The parent PM in the footer, as a link to it; it opens the PM, not the card.
function PmRef({pm}) {
  return html`
    <a class="pmref" href=${viewUrl(pm)} target="_blank" rel="noopener" aria-label=${'Parent PM ' + pm}>
      <span aria-hidden="true">↑${' '}</span>
      ${pm}
    </a>
  `;
}

// A card for a session with an attention block: quiet, since its level group already says the level.
// The reason sits on the name line (an attention-reason), the step track replaces the todo bar (a
// step-track; the todo bar stays for a session with no workflow steps), a badge shows only where it
// adds something, and the footer holds the parent PM and the actions. A seen session is dimmed.
function AttentionCard({session: s, actions}) {
  const att = s.attention;
  const Reason = get('attention-reason');
  const Track = get('step-track');
  const badge = badgeFor(att);
  const hasSteps = att.steps && att.steps.length > 0;
  return html`
    <div class=${cx('dx-card', 'att', att.level === 'needs' && 'waiting', att.seen_at && 'seen')}>
      <div>
        <div class="hd">
          <div class="title">${s.title || s.name}</div>
          ${
            badge &&
            html`
              <${Badge} tone=${badge.tone}>${badge.text}<//>
            `
          }
        </div>
        <div class="ids">
          <span class="nm">${s.name}</span>
          ${
            s.wi &&
            html`
              <${WorkItem} wi=${s.wi} />
            `
          }
          <span class="rs"><${Reason} att=${att} todo=${s.todo} prs=${s.prs} now=${s.now} /></span>
        </div>
      </div>
      ${
        hasSteps
          ? html`
              <${Track} att=${att} todo=${s.todo} />
            `
          : s.todo &&
            html`
              <${Progress} done=${s.todo[0]} total=${s.todo[1]} blocked=${blockers(s)} />
            `
      }
      ${
        s.context &&
        html`
          <div class="foot"><${ContextBadge} context=${s.context} /></div>
        `
      }
      <${ModelLine} model=${s.model} usage=${usageOf(s)} />
      ${
        (s.pm || actions) &&
        html`
          <div class="foot">
            ${
              s.pm &&
              html`
                <${PmRef} pm=${s.pm} />
              `
            }
            <span class="sp"></span>
            ${actions}
          </div>
        `
      }
    </div>
  `;
}

// The default session-card (registry contract 1). Props: {session, actions?}, where session is
// {name, title?, state, wi?: {kind, ref, url?}, todo?: [done, total], blocked?, stuck?: {state, command?}, needs?, age?, prs?: [pr]}.
// A title, then name, work item and age, then progress, attention badges and a PR block.
// Its status badge resolves through the registry, so a status-badge override shows here too.
// Optional (additive): attention (the node's attention block) and pm (its live PM's name) draw the
// attention card instead. provider: {label, model, usage?} marks a session on a model provider.
// usage: "92k / 258k", for a Codex session with no provider. model: {id, short, via}, the model the
// session runs on and what serves it, as a badge.
export function SessionCard({session, actions}) {
  const s = session;
  if (s.attention)
    return html`
      <${AttentionCard} session=${s} actions=${actions} />
    `;
  const StatusBadge = get('status-badge');
  return html`
    <div class=${cx('dx-card', s.state === 'waiting' && 'waiting')}>
      <div class="hd">
        <div>
          <div class="title">${s.title || s.name}</div>
          <${SessionIds} session=${s} />
        </div>
        <${StatusBadge} state=${s.state} ciWait=${s.ciWait} now=${s.now} />
      </div>
      ${
        s.todo &&
        html`
          <${Progress} done=${s.todo[0]} total=${s.todo[1]} blocked=${blockers(s)} />
        `
      }
      ${notes(s)}
      <${ModelLine} model=${s.model} usage=${usageOf(s)} />
      ${
        s.prs &&
        s.prs.length > 0 &&
        html`
          <div class="prs">
            ${s.prs.map(
              (pr) => html`
                <${PR} key=${pr.repo + pr.n} pr=${pr} />
              `,
            )}
          </div>
        `
      }
      ${
        actions &&
        html`
          <div class="foot">
            <span class="sp"></span>
            ${actions}
          </div>
        `
      }
    </div>
  `;
}
