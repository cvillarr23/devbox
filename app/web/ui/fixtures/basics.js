import {html} from '../base/html.js';
import {Button, IconButton} from '../base/button.js';
import {Badge, CiWaitBadge, ContextBadge, Dot, StatusBadge, PR, PRBadge, WorkItem, Kind, Time} from '../base/badge.js';
import {Progress} from '../base/progress.js';
import {Icon, ICONS} from '../base/icons.js';
import {PRS, HOSTILE} from './data.js';

const row = (...items) => html`
  <div class="cat-row">${items}</div>
`;

export const button = {
  name: 'Button',
  note: 'Four variants, two sizes; default, focus, loading and disabled',
  states: {
    variants: () =>
      row(
        html`
          <${Button} variant="primary">Answer<//>
        `,
        html`
          <${Button}>Open<//>
        `,
        html`
          <${Button} variant="ghost">Cancel<//>
        `,
        html`
          <${Button} variant="danger" icon="trash">Kill<//>
        `,
      ),
    sizes: () =>
      row(
        html`
          <${Button} icon="plus">Default<//>
        `,
        html`
          <${Button} size="sm" icon="refresh">Small<//>
        `,
      ),
    focus: () => html`
      <${Button} focus>Merge<//>
    `,
    loading: () => html`
      <${Button} variant="primary" loading>Sending<//>
    `,
    disabled: () => html`
      <${Button} disabled>Merge<//>
    `,
    'icon buttons': () =>
      row(
        ...['copy', 'refresh', 'terminal', 'dots', 'x'].map(
          (i) => html`
            <${IconButton} icon=${i} label=${i} />
          `,
        ),
      ),
    'hostile label': () => html`
      <${Button}>${HOSTILE}<//>
    `,
  },
};

export const badge = {
  name: 'Badge and status',
  note: 'Tones with icons; status-badge is overridable',
  states: {
    tones: () =>
      row(
        html`
          <${Badge}>42<//>
        `,
        html`
          <${Badge} tone="waiting" icon="flag">2 need you<//>
        `,
        html`
          <${Badge} tone="accent" icon="pulse">Running<//>
        `,
        html`
          <${Badge} tone="done" icon="check">Clear<//>
        `,
        html`
          <${Badge} tone="bad" icon="alert">1 blocker<//>
        `,
        html`
          <${Badge} tone="merged" icon="merged">Merged<//>
        `,
      ),
    'status-badge': () =>
      row(
        ...['waiting', 'working', 'idle', 'done', 'ended', 'unknown'].map(
          (s) => html`
            <${StatusBadge} state=${s} />
          `,
        ),
      ),
    'waiting on CI': () =>
      row(
        html`
          <${StatusBadge} state="idle" ciWait=${{ref: 'acme/web#412', since: 1000}} now=${1000 + 754} />
        `,
        html`
          <${StatusBadge} state="working" ciWait=${{ref: 'acme/web@3fa9c1e', since: 1000}} now=${1000 + 20} />
        `,
        html`
          <${StatusBadge} state="waiting" ciWait=${{ref: 'acme/web#412', since: 1000}} now=${1000 + 754} />
        `,
        html`
          <${CiWaitBadge} ciWait=${{ref: 'acme/web#412', since: 1000}} now=${1000 + 7500} />
        `,
        html`
          <${CiWaitBadge} ciWait=${null} />
        `,
      ),
    'context-badge': () =>
      row(
        html`
          <${ContextBadge} context=${{level: 'warn', pct: 62, turnCost: 0.04}} />
        `,
        html`
          <${ContextBadge} context=${{level: 'high', pct: 85, turnCost: 0.17}} />
        `,
        html`
          <${ContextBadge} context=${{level: 'high', pct: 91}} />
        `,
        html`
          <${ContextBadge} context=${{level: 'warn', pct: 60, turnCost: 0.004}} />
        `,
        html`
          <${ContextBadge} context=${null} />
        `,
      ),
    dots: () =>
      row(
        html`
          <${Dot} tone="waiting" pulse />
        `,
        html`
          <${Dot} tone="accent" />
        `,
        html`
          <${Dot} />
        `,
        html`
          <${Dot} tone="done" />
        `,
        html`
          <${Dot} tone="bad" />
        `,
      ),
    kinds: () =>
      row(
        ...['do', 'check', 'decide', 'fix', 'pr', 'blocker', 'note'].map(
          (k) => html`
            <${Kind} k=${k} />
          `,
        ),
        html`
          <${Time} t="11:02" />
        `,
      ),
  },
};

export const pr = {
  name: 'Pull requests and work items',
  note: "GitHub's PR colours and icons, a checks icon, GitHub or Jira work items",
  states: {
    'pr lines': () => html`
      <div class="cat-col">
        ${PRS.map(
          (p) => html`
            <${PR} pr=${p} />
          `,
        )}
      </div>
    `,
    'pr-badge': () =>
      row(
        ...['open', 'draft', 'merged', 'closed'].map(
          (s, i) => html`
            <${PRBadge} pr=${{repo: 'acme/web', n: 410 + i, state: s}} />
          `,
        ),
      ),
    'pr-badge review': () =>
      row(
        ...['in_review', 'changes_requested', 'approved', 'merge_ready'].map(
          (r, i) => html`
            <${PRBadge} pr=${{repo: 'acme/web', n: 420 + i, state: 'open', review: r}} />
          `,
        ),
        html`
          <${PRBadge} pr=${{repo: 'acme/api', n: 415, state: 'open', checks: 'fail', failed: ['lint', 'unit tests']}} />
        `,
      ),
    'work items': () =>
      row(
        html`
          <${WorkItem} wi=${{kind: 'github', ref: 'acme/web#369', url: 'https://github.com/acme/web/issues/369'}} />
        `,
        html`
          <${WorkItem} wi=${{kind: 'jira', ref: 'JIRA-214'}} />
        `,
      ),
    'unsafe url': () => html`
      <${PR}
        pr=${{repo: 'acme/web', n: 1, state: 'open', title: 'javascript: link is dropped', url: 'javascript:alert(1)'}}
      />
    `,
  },
};

export const progress = {
  name: 'Progress',
  note: 'Agent todo progress on cards, rail rows and the todo widget',
  states: {
    'in progress': () => html`
      <${Progress} done=${3} total=${7} />
    `,
    blocked: () => html`
      <${Progress} done=${2} total=${9} blocked />
    `,
    complete: () => html`
      <${Progress} done=${5} total=${5} />
    `,
    empty: () => html`
      <${Progress} done=${0} total=${0} />
    `,
    'thin, no label': () => html`
      <${Progress} done=${5} total=${6} thin label=${false} />
    `,
    'near a limit': () => html`
      <${Progress}
        done=${12.4}
        total=${15}
        label=${false}
        tone="waiting"
        name="Spending limit"
        text="$12.40 of $15.00 this month"
      />
    `,
    'at a limit': () => html`
      <${Progress}
        done=${15}
        total=${15}
        label=${false}
        tone="bad"
        name="Spending limit"
        text="$15.20 of $15.00 this month"
      />
    `,
  },
};

export const icons = {
  name: 'Icons',
  note: 'Lucide paths, decorative; the control carries the label',
  states: {
    all: () => html`
      <div class="cat-row">
        ${Object.keys(ICONS).map(
          (n) => html`
            <span class="cat-icon" title=${n}><${Icon} n=${n} /></span>
          `,
        )}
      </div>
    `,
  },
};
