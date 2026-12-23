import {html, cx} from '../base/html.js';
import {Badge, ContextBadge, StuckBadge, PR, WorkItem} from '../base/badge.js';
import {get} from '../widgets/registry.js';
import {Progress} from '../base/progress.js';

// A plain card. tone="waiting" gives the amber border used for anything waiting on the user.
export function Card({tone, title, right, children, footer}) {
  return html`<div class=${cx('dx-card', tone)}>
    ${(title || right) && html`<div class="hd"><div class="title">${title}</div>${right}</div>`}
    ${children}${footer && html`<div class="foot"><span class="sp"></span>${footer}</div>`}</div>`;
}

function SessionIds({session}) {
  return html`<div class="ids"><span class="nm">${session.name}</span>${session.wi && html`<${WorkItem} wi=${session.wi}/>`}${session.age && html`<span>${session.age} ago</span>`}</div>`;
}

// `blocked` is true (one blocked step) or the number of blocked steps.
const blockers = (session) => (session.blocked === true ? 1 : Number(session.blocked) || 0);

function attention(session) {
  if (!session.needs && !session.blocked && !session.context && !session.stuck) return null;
  return html`<div class="foot"><${StuckBadge} stuck=${session.stuck}/><${ContextBadge} context=${session.context}/>${session.needs ? html`<${Badge} tone="waiting" icon="flag">${session.needs} need you<//>` : null}${session.blocked ? html`<${Badge} tone="bad" icon="alert">${blockers(session)} ${blockers(session) === 1 ? 'blocker' : 'blockers'}<//>` : null}</div>`;
}

// The default session-card (registry contract 1). Props: {session, actions?}, where session is
// {name, title?, state, wi?: {kind, ref, url?}, todo?: [done, total], blocked?, stuck?: {state, command?}, needs?, age?, prs?: [pr]}.
// A title, then name, work item and age, then progress, attention badges and a PR block.
// Its status badge resolves through the registry, so a status-badge override shows here too.
export function SessionCard({session, actions}) {
  const s = session;
  const StatusBadge = get('status-badge');
  return html`<div class=${cx('dx-card', s.state === 'waiting' && 'waiting')}>
    <div class="hd"><div><div class="title">${s.title || s.name}</div><${SessionIds} session=${s}/></div><${StatusBadge} state=${s.state} ciWait=${s.ciWait} now=${s.now}/></div>
    ${s.todo && html`<${Progress} done=${s.todo[0]} total=${s.todo[1]} blocked=${blockers(s)}/>`}
    ${attention(s)}
    ${s.prs && s.prs.length > 0 && html`<div class="prs">${s.prs.map((pr) => html`<${PR} key=${pr.repo + pr.n} pr=${pr}/>`)}</div>`}
    ${actions && html`<div class="foot"><span class="sp"></span>${actions}</div>`}</div>`;
}
