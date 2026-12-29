import {useState} from 'preact/hooks';
import {html} from '../base/html.js';
import {RailRow, RailGroup, RailActions, RailFold, StateDot} from '../containers/rail.js';
import {TabBar} from '../containers/tabbar.js';
import {Badge, PRBadge, WorkItem, Dot} from '../base/badge.js';
import {Icon} from '../base/icons.js';
import {IconButton, Button} from '../base/button.js';
import {Select} from '../base/fields.js';
import {SESSIONS, HOSTILE} from './data.js';

const menu = html`
  <${IconButton} icon="dots" label="Session actions" />
`;
const frame = (children, width = 290) => html`
  <nav
    class="dx-rail-demo"
    aria-label="Child sessions"
    style=${{width: width + 'px', display: 'grid', gap: '2px', padding: 'var(--s-3)', background: 'var(--surface)', border: '1px solid var(--line)', borderRadius: 'var(--r-panel)'}}
  >
    ${children}
  </nav>
`;

// A child row as the workspace draws it: name, needs, PRs and work item on the meta line, todo under it.
function child(s, {current, depth, twisty, prompts, unread, below} = {}) {
  const meta = html`
    <span class="mono">${s.name}</span>
    ${
      prompts &&
      html`
        <${Badge} tone="waiting">⚑ ${prompts}<//>
      `
    }${
      unread &&
      html`
        <${Badge} tone="accent">✉ ${unread}<//>
      `
    }
    ${
      s.needs &&
      html`
        <${Badge} tone="waiting" icon="flag">needs ${s.needs}<//>
      `
    }${(s.prs || []).map(
      (pr) => html`
        <${PRBadge} key=${pr.n} pr=${pr} />
      `,
    )}
    ${
      s.wi &&
      html`
        <${WorkItem} wi=${s.wi} />
      `
    }${
      below &&
      html`
        <span>${below}</span>
      `
    }
  `;
  return html`
    <${RailRow}
      lead=${html`
        <${StateDot} state=${s.state} />
      `}
      title=${s.title || s.name}
      time=${s.age}
      meta=${meta}
      todo=${s.todo}
      blocked=${s.blocked}
      current=${current}
      depth=${depth}
      twisty=${twisty}
      menu=${menu}
      onClick=${() => {}}
    />
  `;
}

const needsRow = (current) => html`
  <${RailRow}
    lead=${html`
      <span class="k-decide"><${Icon} n="flag" /></span>
    `}
    title="Needs me"
    current=${current}
    onClick=${() => {}}
    count=${html`
      <${Badge} tone="waiting">6<//>
    `}
    meta="2 prompts · 4 items"
  />
`;

// The whole rail with working fold and selection, as the PM workspace shows it.
function RailDemo() {
  const [cur, setCur] = useState('needs');
  const [open, setOpen] = useState(false);
  const pick = (id) => () => setCur(id);
  const row = (s, extra) => html`
    <${RailRow}
      lead=${html`
        <${StateDot} state=${s.state} />
      `}
      title=${s.title}
      time=${s.age}
      todo=${s.todo}
      blocked=${s.blocked}
      menu=${menu}
      meta=${html`
        <span class="mono">${s.name}</span>
        ${
          s.needs &&
          html`
            <${Badge} tone="waiting" icon="flag">needs ${s.needs}<//>
          `
        }${s.prs.map(
          (pr) => html`
            <${PRBadge} key=${pr.n} pr=${pr} />
          `,
        )}
      `}
      current=${cur === s.name}
      onClick=${pick(s.name)}
      ...${extra}
    />
  `;
  return frame(html`
    <${RailRow}
      lead=${html`
        <span class="k-decide"><${Icon} n="flag" /></span>
      `}
      title="Needs me"
      current=${cur === 'needs'}
      onClick=${pick('needs')}
      count=${html`
        <${Badge} tone="waiting">6<//>
      `}
      meta="2 prompts · 4 items"
    />
    <${RailRow}
      lead=${html`
        <${Icon} n="message" />
      `}
      title="Messages"
      current=${cur === 'messages'}
      onClick=${pick('messages')}
      count=${html`
        <${Badge} tone="accent">1<//>
      `}
    />
    <${RailRow}
      lead=${html`
        <${StateDot} state="idle" />
      `}
      title="Widget epic (this session)"
      current=${cur === 'pm'}
      onClick=${pick('pm')}
    />
    <${RailGroup} label="Children" count=${4}>
      ${row(SESSIONS.waiting)}
      ${row(SESSIONS.blocked, {
        twisty: {open, count: 1, onToggle: () => setOpen(!open)},
        lead: html`
          <${StateDot} state=${open ? 'working' : 'waiting'} />
        `,
      })}
      ${open && row(SESSIONS.done, {depth: 1})}${row(SESSIONS.working)}
    <//>
    <${RailGroup} label="Shells">
      <${RailRow}
        lead=${html`
          <${Icon} n="terminal" />
        `}
        title="api-214-sh"
        menu=${menu}
        current=${cur === 'sh'}
        onClick=${pick('sh')}
      />
    <//>
    <${RailActions}>
      <${Button} size="sm" icon="plus">Shell<//>
      <${Button} size="sm">Adopt…<//>
      <${Button} size="sm" icon="plus">New child…<//>
      <${Select}
        value="off"
        label="Merge policy"
        options=${[
          {value: 'off', label: 'Merge: off'},
          {value: 'auto-merge', label: 'Merge: GitHub auto-merge'},
        ]}
      />
      <div class="dx-rr-note">devbox never merges.</div>
    <//>
    <${RailRow}
      lead=${html`
        <${Icon} n="globe" />
      `}
      title="Browser"
      onClick=${() => {}}
      count=${html`
        <${Dot} tone="accent" />
      `}
    />
    <${RailGroup} label="Ended" count=${1} folded>
      <${RailRow}
        ended
        lead=${html`
          <${Dot} />
        `}
        title="Approve flow for staging"
        meta=${html`
          <span class="mono">ui-371</span>
        `}
      />
    <//>
  `);
}

// The rail folded to dots, as the session page shows it below 1440px or once folded.
export function dotsRail({current = 'ui-369', error} = {}) {
  const dot = (s, waiting) => html`
    <${RailRow}
      dots
      lead=${html`
        <${StateDot} state=${s.state} />
      `}
      title=${s.title}
      current=${current === s.name}
      onClick=${() => {}}
      count=${
        waiting > 0 &&
        html`
          <${Badge} tone="waiting">${waiting}<//>
        `
      }
    />
  `;
  return html`
    <${RailFold} folded onToggle=${() => {}} />
    ${
      error &&
      html`
        <${RailRow}
          dots
          lead=${html`
            <span class="k-blocker"><${Icon} n="alert" /></span>
          `}
          title=${error}
          onClick=${() => {}}
        />
      `
    }
    <${RailRow}
      dots
      lead=${html`
        <span class="k-decide"><${Icon} n="flag" /></span>
      `}
      title="Needs me"
      count=${html`
        <${Badge} tone="waiting">6<//>
      `}
      current=${current === 'needs'}
      onClick=${() => {}}
    />
    <${RailRow}
      dots
      lead=${html`
        <${Icon} n="message" />
      `}
      title="Messages"
      count=${html`
        <${Badge} tone="accent">1<//>
      `}
      onClick=${() => {}}
    />
    <${RailRow}
      dots
      lead=${html`
        <${StateDot} state="idle" />
      `}
      title="Widget epic (this session)"
      onClick=${() => {}}
    />
    <${RailGroup} dots label="Children">
      ${dot(SESSIONS.waiting, 3)}${dot(SESSIONS.blocked, 1)}${dot(SESSIONS.working, 0)}${dot(SESSIONS.idle, 0)}
    <//>
    <${RailGroup} dots label="Shells">
      <${RailRow}
        dots
        lead=${html`
          <${Icon} n="terminal" />
        `}
        title="api-214-sh"
        onClick=${() => {}}
      />
    <//>
    <${RailRow}
      dots
      lead=${html`
        <${Icon} n="globe" />
      `}
      title="Browser"
      onClick=${() => {}}
    />
  `;
}

export const rail = {
  name: 'Rail',
  note: 'PM workspace rail rows: lead dot, title and time, meta line, todo bar; section heads and the fold',
  states: {
    default: () => html`
      <${RailDemo} />
    `,
    current: () => frame(child(SESSIONS.waiting, {current: true, prompts: 1, unread: 2})),
    folded: () =>
      frame(
        child(SESSIONS.blocked, {
          twisty: {open: false, count: 3, onToggle: () => {}},
          below: '3 below: 2 working, 1 waiting',
        }),
      ),
    nested: () =>
      frame(html`
        ${child(SESSIONS.blocked, {twisty: {open: true, count: 1, onToggle: () => {}}})}${child(SESSIONS.done, {depth: 1})}
      `),
    needsMe: () => frame(needsRow(true)),
    ended: () =>
      frame(html`
        <${RailGroup} label="Ended" count=${2} folded>
          <${RailRow}
            ended
            lead=${html`
              <${Dot} />
            `}
            title="Approve flow for staging"
          />
          <${RailRow}
            ended
            lead=${html`
              <${Dot} />
            `}
            title="Old docs pass"
          />
        <//>
      `),
    bare: () => frame(child(SESSIONS.bare)),
    longText: () => frame(child(SESSIONS.longName, {prompts: 12, unread: 30})),
    narrow: () => frame(child(SESSIONS.blocked, {prompts: 2}), 220),
    hostile: () =>
      frame(
        child({
          ...SESSIONS.waiting,
          name: HOSTILE,
          title: HOSTILE,
          wi: {kind: 'github', ref: HOSTILE, url: 'javascript:alert(1)'},
        }),
      ),
    unfolded: () =>
      frame(html`
        <${RailFold} onToggle=${() => {}} />
        ${needsRow(false)}${child(SESSIONS.working)}
      `),
    dots: () => frame(dotsRail(), 56),
    dotsNeedsCurrent: () => frame(dotsRail({current: 'needs'}), 56),
    dotsError: () => frame(dotsRail({error: 'Could not adopt a session: network error'}), 56),
    dotsHostile: () =>
      frame(
        html`
          <${RailRow}
            dots
            lead=${html`
              <${StateDot} state="waiting" />
            `}
            title=${HOSTILE}
            onClick=${() => {}}
          />
        `,
        56,
      ),
  },
};

function TabsDemo({manager}) {
  const [active, setActive] = useState('prompts');
  const tabs = [
    {id: 'prompts', label: 'Needs me', icon: 'flag', count: 6},
    manager
      ? {id: 'board', label: 'Board', icon: 'board', count: 2, tone: 'accent'}
      : {id: 'children', label: 'Children', icon: 'list', count: 1, tone: 'accent'},
    {id: 'terminal', label: 'Terminal', icon: 'terminal'},
    {id: 'widgets', label: 'Widgets', icon: 'sliders', count: 3},
  ];
  return html`
    <nav
      aria-label="Workspace"
      style=${{display: 'flex', width: '380px', background: 'var(--surface)', borderTop: '1px solid var(--line)'}}
    >
      <${TabBar} tabs=${tabs} active=${active} onPick=${setActive} />
    </nav>
  `;
}

export const tabbar = {
  name: 'Tab bar',
  note: 'The phone workspace tabs: icon over label, counts where something waits',
  states: {
    default: () => html`
      <${TabsDemo} />
    `,
    manager: () => html`
      <${TabsDemo} manager />
    `,
    noCounts: () => html`
      <nav aria-label="Workspace" style=${{display: 'flex', width: '380px'}}>
        <${TabBar}
          active="terminal"
          tabs=${[
            {id: 'prompts', label: 'Needs me', icon: 'flag'},
            {id: 'children', label: 'Children', icon: 'list'},
            {id: 'terminal', label: 'Terminal', icon: 'terminal'},
          ]}
        />
      </nav>
    `,
  },
};
