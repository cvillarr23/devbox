import {html} from '../base/html.js';
import {get} from '../widgets/registry.js';
import {List, Row} from '../containers/list.js';
import {LegacyWidget} from '../widgets/legacy-widget.js';
import {SESSIONS, PRS, ATTENTION, NOW} from './data.js';

// Rendered through the registry, so the catalog shows an installed override in place of the default.
export const registry = {
  name: 'Registry',
  note: 'The overridable components, rendered through get(name)',
  states: {
    'session-card': () => {
      const C = get('session-card');
      return html`
        <${C} session=${SESSIONS.working} />
      `;
    },
    'widget-shell': () => {
      const C = get('widget-shell');
      return html`
        <${C} title="Needs me">
          <${List}><${Row} title="One item" /><//>
        <//>
      `;
    },
    'status-badge': () => {
      const C = get('status-badge');
      return html`
        <${C} state="waiting" />
      `;
    },
    'pr-badge': () => {
      const C = get('pr-badge');
      return html`
        <${C} pr=${PRS[0]} />
      `;
    },
    'attention-reason': () => {
      const C = get('attention-reason');
      return html`
        <${C} att=${ATTENTION.ciRed} now=${NOW} />
      `;
    },
    'step-track': () => {
      const C = get('step-track');
      return html`
        <div style=${{maxWidth: '320px'}}><${C} att=${ATTENTION.prReady} /></div>
      `;
    },
  },
};

// Today's widget form: the adapter mounts it unchanged once the page runs its effects.
const LEGACY = {
  id: 'hello',
  title: 'Hello',
  mount(el, ctx) {
    el.textContent = `Mounted by the legacy adapter for ${ctx.session}.`;
  },
};
const BROKEN = {
  id: 'broken',
  title: 'Broken',
  mount() {
    throw new Error('mount threw');
  },
};

export const legacy = {
  name: 'Legacy widget',
  note: 'registerWidget({mount}) widgets inside the widget shell, unchanged',
  states: {
    mounted: () => html`
      <${get('widget-shell')} title="Hello (legacy)"><${LegacyWidget} widget=${LEGACY} ctx=${{session: 'ui-369'}} /><//>
    `,
    'mount throws': () => html`
      <${get('widget-shell')} title="Broken (legacy)">
        <${LegacyWidget} widget=${BROKEN} ctx=${{session: 'ui-369'}} />
      <//>
    `,
  },
};
