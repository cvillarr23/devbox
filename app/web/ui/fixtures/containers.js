import {html} from '../base/html.js';
import {Card, SessionCard} from '../containers/card.js';
import {Empty, ErrorRetry, Loading} from '../base/states.js';
import {TopBar} from '../containers/topbar.js';
import {Button, IconButton} from '../base/button.js';
import {Badge} from '../base/badge.js';
import {Icon} from '../base/icons.js';
import {Menu} from '../containers/menu.js';
import {Modal, Sheet} from '../containers/overlay.js';
import {Cmd} from '../base/cmd.js';
import {SESSIONS, MENU, ATTENTION, NOW} from './data.js';
import {actionItems, KillBody, SucceedBody} from '../session/session-actions.js';

const actions = () => html`
  <${Button} size="sm" variant="ghost" icon="terminal">Terminal<//>
  <${Button} size="sm">Open<//>
  <${Menu} items=${MENU} />
`;

// Attention cards as home draws them: the one action that fits the reason, then ⋯.
const act = (label, primary) => html`
  <${Button} size="sm" variant=${primary ? 'primary' : undefined}>${label}<//>
  <${Menu} items=${MENU} />
`;
const PR231 = [{repo: 'acme/web', n: 231, state: 'open', checks: 'pass', url: 'https://github.com/acme/web/pull/231'}];
const att = (name, title, wi, attention, extra = {}) => ({
  name,
  title,
  state: 'working',
  wi: {kind: 'github', ref: wi, url: 'https://github.com/acme/web/issues/' + wi.slice(1)},
  attention,
  now: NOW,
  prs: [],
  ...extra,
});
const ATT = {
  prReady: att('api-auth', 'Rate-limit the login endpoint', '#212', ATTENTION.prReady, {prs: PR231}),
  ciRed: att('ci-upload', 'Fix flaky upload test', '#219', ATTENTION.ciRed),
  question: att('pm-web', 'Web dashboard epic', '#120', ATTENTION.question),
  unreaped: att('docs-pass', 'Docs pass for settings', '#205', ATTENTION.unreaped, {pm: 'pm-web'}),
  stalled: att('ui-chips', 'Theme picker chips', '#214', ATTENTION.stalled, {todo: [3, 7]}),
  plain: att('scratch', '', '#1', ATTENTION.idle, {wi: undefined, todo: [2, 5]}),
};

export const card = {
  name: 'Session card',
  note: 'Overridable session-card: with an attention block, the quiet card (reason, step track, action); without, title, name, progress, badges and PRs',
  states: {
    'attention: PR ready': () => html`
      <${SessionCard} session=${ATT.prReady} actions=${act('Review PR')} />
    `,
    'attention: CI red': () => html`
      <${SessionCard} session=${ATT.ciRed} actions=${act('Open checks')} />
    `,
    'attention: question on a PM': () => html`
      <${SessionCard} session=${ATT.question} actions=${act('Answer', true)} />
    `,
    'attention: unreaped child, seen': () => html`
      <${SessionCard} session=${ATT.unreaped} actions=${act('Tell PM')} />
    `,
    'attention: stalled': () => html`
      <${SessionCard} session=${ATT.stalled} actions=${act('Nudge')} />
    `,
    'attention: no workflow, todo bar': () => html`
      <${SessionCard}
        session=${ATT.plain}
        actions=${html`
          <${Menu} items=${MENU} />
        `}
      />
    `,
    'attention: narrow': () => html`
      <div style=${{maxWidth: '300px'}}>
        <${SessionCard} session=${{...ATT.stalled, name: 'a-rather-long-session-name'}} actions=${act('Nudge')} />
      </div>
    `,
    waiting: () => html`
      <${SessionCard} session=${SESSIONS.waiting} actions=${actions()} />
    `,
    'PR checks failing, PRs in two repos': () => html`
      <${SessionCard} session=${SESSIONS.blocked} />
    `,
    'PR checks passing': () => html`
      <${SessionCard} session=${SESSIONS.working} />
    `,
    'with its card actions and notes': () => html`
      <${SessionCard}
        session=${SESSIONS.working}
        actions=${html`
          <${Badge}>2 children<//>
          ${actions()}
        `}
      />
    `,
    narrow: () => html`
      <div style=${{maxWidth: '260px'}}><${SessionCard} session=${SESSIONS.blocked} actions=${actions()} /></div>
    `,
    idle: () => html`
      <${SessionCard} session=${SESSIONS.idle} />
    `,
    'costly context': () => html`
      <${SessionCard} session=${{...SESSIONS.working, context: {level: 'high', pct: 84, turnCost: 0.16}}} />
    `,
    'plan model': () => html`
      <${SessionCard}
        session=${{...SESSIONS.working, model: {id: 'claude-opus-5-5', short: 'Opus 5.5', via: 'Claude plan'}}}
      />
    `,
    'provider model': () => html`
      <${SessionCard}
        session=${{
          ...SESSIONS.working,
          model: {id: 'z-ai/glm-5.3', short: 'glm-5.3', via: 'OpenRouter'},
          provider: {label: 'OpenRouter', model: 'z-ai/glm-5.3', usage: '92k / 1M · $0.41'},
        }}
      />
    `,
    'Codex model and usage': () => html`
      <${SessionCard}
        session=${{...SESSIONS.working, usage: '92k / 258k', model: {id: 'gpt-5.5', short: 'gpt-5.5', via: 'Codex plan'}}}
      />
    `,
    'long model id': () => html`
      <div style=${{maxWidth: '260px'}}>
        <${SessionCard}
          session=${{
            ...SESSIONS.blocked,
            model: {
              id: 'meta-llama/llama-3.3-70b-instruct-with-a-very-long-variant-name:free',
              short: 'llama-3.3-70b-instruct-with-a-very-long-variant-name:free',
              via: 'OpenRouter',
            },
            provider: {label: 'OpenRouter', model: '', usage: '40k / 128k'},
          }}
        />
      </div>
    `,
    'unknown model': () => html`
      <${SessionCard} session=${{...SESSIONS.working, usage: '92k / 258k'}} />
    `,
    done: () => html`
      <${SessionCard} session=${SESSIONS.done} />
    `,
    'long name': () => html`
      <${SessionCard} session=${SESSIONS.longName} />
    `,
    'name only': () => html`
      <${SessionCard} session=${SESSIONS.bare} />
    `,
    'plain card': () => html`
      <${Card}
        tone="waiting"
        title="Notes changed outside this page"
        footer=${html`
          <${Button} size="sm" variant="ghost">Keep mine<//>
          <${Button} size="sm">Load theirs<//>
        `}
      >
        Probably by an agent.
      <//>
    `,
  },
};

export const states = {
  name: 'Empty, loading and error',
  note: 'Short copy, no repeated information',
  states: {
    empty: () => html`
      <div class="dx-section"><${Empty} title="Nothing needs you right now." /></div>
    `,
    'empty, big': () => html`
      <div class="dx-section">
        <${Empty} big title="No activity yet." hint="Decisions, fixes and PRs from this session show up here." />
      </div>
    `,
    loading: () => html`
      <div class="dx-section"><${Loading} /></div>
    `,
    error: () => html`
      <div class="dx-section"><${ErrorRetry} text="502: Could not load events" /></div>
    `,
  },
};

export const topbar = {
  name: 'Top bar',
  note: 'Breadcrumb on the left, grouped actions on the right, one control height',
  states: {
    session: () => html`
      <${TopBar}
        crumb=${html`
          <${Icon} n="left" />
          <span>Sessions</span>
          <${Icon} n="right" />
          <span>pm-ui</span>
          <${Icon} n="right" />
          <b>Needs-me widget and card badge</b>
        `}
      >
        <span class="tgrp">
          <${Button} variant="ghost" icon="handoff">Hand off<//>
          <${Button} variant="ghost" icon="globe">Browser<//>
        </span>
        <span class="div"></span>
        <span class="tgrp">
          <${Badge} tone="done" icon="check">Connected<//>
          <${IconButton} icon="sliders" label="Settings" />
        </span>
      <//>
    `,
    home: () => html`
      <${TopBar}
        crumb=${html`
          <b>Sessions</b>
          <${Badge} tone="waiting" icon="flag">3 need you<//>
        `}
      >
        <span class="tgrp">
          <${Button} variant="ghost" icon="search">Filter<//>
          <${Button} variant="primary" icon="plus">New session<//>
        </span>
      <//>
    `,
  },
};

export const menu = {
  name: 'Menu',
  note: 'Overflow menu; destructive items sit last, in red, after a divider',
  states: {
    closed: () => html`
      <${Menu} items=${MENU} />
    `,
    open: () => html`
      <div class="cat-menu"><${Menu} items=${MENU} defaultOpen /></div>
    `,
    'hand-off suggested': () => html`
      <div class="cat-menu">
        <${Menu}
          items=${[{id: 'handoff', icon: 'handoff', label: 'Hand off'}, {id: 'succeed', icon: 'handoff', label: 'Hand off to a new session…', suggested: true, hint: 'Context is large'}, '-', {id: 'kill', icon: 'trash', label: 'Kill session…', danger: true}]}
          defaultOpen
        />
      </div>
    `,
  },
};

export const overlay = {
  name: 'Modal and sheet',
  note: 'Desktop modal on a scrim with actions in a footer; phone bottom sheet with stacked actions',
  states: {
    modal: () => html`
      <div class="cat-stage">
        <${Modal}
          title="Discard your edits to Notes?"
          sub="The agent changed the notes while you were editing."
          onClose=${() => {}}
          footer=${html`
            <${Button} variant="ghost">Keep editing<//>
            <${Button} variant="danger">Discard<//>
          `}
        />
      </div>
    `,
    sheet: () => html`
      <div class="cat-stage sheet" data-density="comfortable">
        <${Sheet}
          title="ui-369 wants to run Bash"
          actions=${html`
            <${Button} variant="primary">Allow once<//>
            <${Button}>Allow for this session<//>
            <${Button} variant="ghost">Deny<//>
          `}
        >
          <${Cmd} text="gh pr ready 412" />
        <//>
      </div>
    `,
  },
};

export const cmd = {
  name: 'Command',
  note: 'A command to copy, with an icon button sized to the field',
  states: {
    default: () => html`
      <${Cmd} text="devbox upgrade --restart" />
    `,
    long: () => html`
      <div style=${{maxWidth: '260px'}}>
        <${Cmd} text="node --test 'app/tests/**/*.test.{cjs,mjs}' --test-reporter=spec" />
      </div>
    `,
  },
};

const PM = {name: 'pm-ui', kind: 'agent'};
const CHILD = {name: 'ui-414', title: 'Session actions menu', kind: 'agent', parent: 'pm-ui'};
const PRS = [
  {repo: 'acme/web', n: 412, state: 'open', title: 'Session actions menu', checks: 'pass'},
  {repo: 'acme/web', n: 415, state: 'draft', title: 'Kill dialog copy'},
];
const NEEDS = [
  {id: 'n1', text: 'Pick a name for the new widget'},
  {id: 'n2', text: 'Approve the staging migration'},
];
const kill = (impact) => () => html`
  <div class="cat-stage">
    <${Modal}
      title="Kill Session actions menu?"
      sub="Ends ui-414 for good."
      footer=${html`
        <${Button} variant="ghost">Keep it<//>
        <${Button} variant="danger" icon="trash">Kill session<//>
      `}
    >
      <${KillBody} session=${CHILD} sessions=${[PM, CHILD]} impact=${impact} onRetry=${() => {}} />
    <//>
  </div>
`;

const KID = {name: 'ui-415', kind: 'agent', parent: 'pm-ui:0'};
const succeed = (impact) => () => html`
  <div class="cat-stage">
    <${Modal}
      title="Hand pm-ui off to a new session?"
      sub="Asks the agent in pm-ui to hand over and end."
      footer=${html`
        <${Button} variant="ghost">Not now<//>
        <${Button} variant="primary" icon="handoff">Hand off<//>
      `}
    >
      <${SucceedBody} session=${PM} sessions=${[PM, CHILD, KID]} impact=${impact} onRetry=${() => {}} />
    <//>
  </div>
`;

export const sessionActions = {
  name: 'Session actions',
  note: 'The ⋯ menu on cards, rail rows, the child view and the top bar; Kill and Hand off to a new session ask first and list what moves',
  states: {
    'menu, every action': () => html`
      <div class="cat-menu"><${Menu} label="Session actions" items=${actionItems(CHILD)} defaultOpen /></div>
    `,
    "menu on the session's own page": () => html`
      <div class="cat-menu">
        <${Menu} label="Session actions" items=${actionItems(CHILD, {hide: ['open', 'terminal']})} defaultOpen />
      </div>
    `,
    'menu for a scratch shell': () => html`
      <div class="cat-menu">
        <${Menu} label="Session actions" items=${actionItems({name: 'ui-414-sh', kind: 'shell'})} defaultOpen />
      </div>
    `,
    'menu with page entries': () => html`
      <div class="cat-menu">
        <${Menu}
          label="Session actions"
          items=${actionItems(CHILD, {extra: [{id: 'message', icon: 'message', label: 'Message'}]})}
          defaultOpen
        />
      </div>
    `,
    'kill: hand-up items and PRs': kill({loading: false, error: '', needs: NEEDS, prs: PRS}),
    'kill: nothing open': kill({loading: false, error: '', needs: [], prs: []}),
    'kill: loading': kill({loading: true, error: '', needs: [], prs: []}),
    'kill: could not load': kill({loading: false, error: 'Request failed (502)', needs: [], prs: []}),
    'hand off to a new session: children and items move': succeed({loading: false, error: '', needs: NEEDS, prs: []}),
    'hand off to a new session: no children': succeed({loading: false, error: '', needs: [], prs: [], sessions: [PM]}),
    'hand off to a new session: could not load': succeed({
      loading: false,
      error: 'Request failed (502)',
      needs: [],
      prs: [],
    }),
  },
};
