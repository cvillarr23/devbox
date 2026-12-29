// What the rail and the child header both show for a session: its PR pills, its work item and
// its ⋯ menu.
import {html, registry, WorkItem, SessionActions} from 'devbox/ui';
import {cardPr} from '../ui/session/home-model.js';
import {detach} from '../ui/session/membership.js';
import {M, ws, isPhone, hideKey} from './state.js';
import {render, showMessages} from './index.js';
import {setMaximized, syncFrames} from './frames.js';
import {showRailError} from './rail.js';

// A PR as the overridable pr-badge pill, linked when it has a URL; a PR without a ref shows nothing.
export function PrPill({pr}) {
  const props = cardPr(pr);
  if (!props) return null;
  const Pill = registry.get('pr-badge');
  return props.url
    ? html`
        <a href=${props.url} target="_blank" rel="noopener noreferrer"><${Pill} pr=${props} /></a>
      `
    : html`
        <${Pill} pr=${props} />
      `;
}

export const PrPills = ({node}) =>
  M.prList(node).map(
    (pr, i) => html`
      <${PrPill} key=${i} pr=${pr} />
    `,
  );

// The work item with its title; the full label (provider, key, state, title) is its tooltip.
export function WorkItemPill({item}) {
  const label = M.workItemLabel(item);
  if (!label) return null;
  return html`
    <${WorkItem}
      title=${label.title}
      wi=${{kind: item.provider === 'jira' ? 'jira' : 'github', ref: label.text, url: label.url || undefined}}
    />
  `;
}

// A child's own menu items: Maximize (the header, on a desktop), Hide terminal, Message and Detach.
function childItems(n, inHeader) {
  if (n.kind === 'shell') return [];
  const hidden = !!ws.ctx.prefs.get(hideKey(), false);
  return [
    inHeader && !isPhone() && {id: 'maximize', icon: 'split', label: 'Maximize', run: () => setMaximized(true)},
    {
      id: 'hide-terminal',
      icon: 'terminal',
      label: hidden ? 'Show terminal' : 'Hide terminal',
      run: () => {
        ws.ctx.prefs.set(hideKey(), !hidden);
        render();
        syncFrames();
      },
    },
    {id: 'message', icon: 'message', label: 'Message', run: () => showMessages(n.name)},
    {id: 'detach', icon: 'handoff', label: 'Detach', run: () => detach(n.name, ws.ctx.pm)},
  ].filter(Boolean);
}

// The session's ⋯ menu (Open, Terminal, Hand off, Restart, Kill, and the child's own items).
export function SessionMenu({n, inHeader}) {
  return html`
    <${SessionActions}
      session=${n}
      extra=${childItems(n, inHeader)}
      urls=${{terminal: M.terminalHref(n.name, ws.ctx.pm, isPhone())}}
      beforeInput=${(s) => ws.leases.event(s.name, 'blur')}
      onError=${showRailError}
    />
  `;
}
