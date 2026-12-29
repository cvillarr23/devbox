// The session page's panes at each layout, drawn with the page's own .dx-panes rules and the widths
// ui/session/pane-layout-model.js gives at that window width. Each frame is scaled down to fit the catalog.
import {html} from '../base/html.js';
import {Splitter} from '../containers/splitter.js';
import {Section, Stack} from '../containers/section.js';
import {RailRow, RailGroup, RailFold, StateDot} from '../containers/rail.js';
import {TabBar} from '../containers/tabbar.js';
import {Badge} from '../base/badge.js';
import {Icon} from '../base/icons.js';
import {List, Row} from '../containers/list.js';
import {layoutOf, paneWidths, railDots, RAIL, SIDE} from '../session/pane-layout-model.js';
import {dotsRail} from './rail.js';
import {SESSIONS} from './data.js';

const TERM =
  'claude · ui-369 · acme/web#369\n\n● Needs-me widget and card badge\n● Reading the work item and the repo layout…\n\n> _';
const HEIGHT = 560;

function fullRail() {
  const row = (s, current) => html`
    <${RailRow}
      lead=${html`
        <${StateDot} state=${s.state} />
      `}
      title=${s.title}
      time=${s.age}
      current=${current}
      onClick=${() => {}}
      meta=${html`
        <span class="mono">${s.name}</span>
        ${
          s.needs &&
          html`
            <${Badge} tone="waiting" icon="flag">needs ${s.needs}<//>
          `
        }
      `}
      todo=${s.todo}
      blocked=${s.blocked}
    />
  `;
  return html`
    <${RailFold} onToggle=${() => {}} />
    <${RailRow}
      lead=${html`
        <span class="k-decide"><${Icon} n="flag" /></span>
      `}
      title="Needs me"
      count=${html`
        <${Badge} tone="waiting">6<//>
      `}
      meta="2 prompts · 4 items"
      onClick=${() => {}}
    />
    <${RailGroup} label="Children" count=${4}>
      ${row(SESSIONS.waiting, true)}${row(SESSIONS.blocked)}${row(SESSIONS.working)}${row(SESSIONS.idle)}
    <//>
  `;
}

const widgets = () => html`
  <div class="dx-panes-demo-widgets">
    <${Stack}>
      <${Section}
        title="Needs me"
        badge=${html`
          <${Badge} tone="waiting">3 open<//>
        `}
      >
        <${List}>
          <${Row} title="Approve the staging deploy" meta="decide · api-214" />
          <${Row} title="Pick the cache policy" meta="decide · ui-369" />
        <//>
      <//>
      <${Section} title="Activity">
        <${List}><${Row} title="Opened PR acme/web#412" meta="pr · ui-369" /><//>
      <//>
      <${Section}
        title="Agent todo"
        defaultOpen=${false}
        badge=${html`
          <${Badge}>3/7<//>
        `}
      />
      <${Section} title="Notes" defaultOpen=${false} />
    <//>
  </div>
`;

const term = () => html`
  <pre class="dx-pane-main dx-panes-demo-term">${TERM}</pre>
`;
const split = (label, value, b) => html`
  <${Splitter} label=${label} value=${value} min=${b.min} max=${b.max} />
`;

// One window WIDTH wide. railFolded / sideFolded / drawer: the user's choices; hasRail: a PM's page.
function Panes({width, hasRail = true, railFolded = false, sideFolded = false, drawer = false}) {
  const layout = layoutOf(width);
  const w = paneWidths({viewport: width, layout, rail: RAIL.def, side: SIDE.def, railFolded, sideFolded, hasRail});
  const dots = hasRail && railDots(layout, railFolded);
  const scale = Math.min(1, 720 / width);
  const style = {
    width: width + 'px',
    height: HEIGHT + 'px',
    zoom: scale,
    '--rail-w': w.rail + 'px',
    '--sidebar-w': (w.side || SIDE.def) + 'px',
  };
  if (layout === 'phone') {
    return html`
      <div class="dx-panes-demo" style=${{...style, display: 'grid', gridTemplateRows: 'minmax(0, 1fr) auto'}}>
        ${term()}
        <nav
          aria-label="Session"
          style=${{display: 'flex', background: 'var(--surface)', borderTop: '1px solid var(--line)'}}
        >
          <${TabBar}
            active="terminal"
            onPick=${() => {}}
            tabs=${[
              {id: 'terminal', label: 'Terminal', icon: 'terminal'},
              {id: 'widgets', label: 'Widgets', icon: 'sliders', count: 3},
            ]}
          />
        </nav>
      </div>
    `;
  }
  return html`
    <div class="dx-panes dx-panes-demo" data-layout=${layout} style=${style}>
      ${
        hasRail &&
        html`
          <nav class=${dots ? 'dx-pane-rail dots' : 'dx-pane-rail'} aria-label="Child sessions">
            ${dots ? dotsRail() : fullRail()}
          </nav>
        `
      }
      ${hasRail && !dots && split('Resize rail', w.rail, RAIL)}${term()}
      ${!sideFolded && layout !== 'drawer' && split('Resize widgets', w.side, SIDE)}
      ${
        !sideFolded &&
        html`
          <aside class=${layout === 'drawer' && drawer ? 'dx-pane-side open' : 'dx-pane-side'} aria-label="Widgets">
            ${widgets()}
          </aside>
        `
      }
    </div>
  `;
}

const frame = (props) => html`
  <div style=${{overflow: 'auto', maxWidth: '100%'}}><${Panes} ...${props} /></div>
`;

export const workspace = {
  name: 'Workspace layout',
  note: 'The session page at 1440, 1200, 1000 and phone width: rail | terminal | widgets, the rail as dots, the widgets as a drawer',
  states: {
    wide1440: () => frame({width: 1440}),
    railFolded1440: () => frame({width: 1440, railFolded: true}),
    widgetsFolded1440: () => frame({width: 1440, sideFolded: true}),
    dots1200: () => frame({width: 1200}),
    drawer1000: () => frame({width: 1000}),
    drawerOpen1000: () => frame({width: 1000, drawer: true}),
    worker1200: () => frame({width: 1200, hasRail: false}),
    phone380: () => frame({width: 380}),
  },
};

const between = (body) => html`
  <div style=${{display: 'flex', height: '120px', border: '1px solid var(--line)', background: 'var(--surface)'}}>
    <div style=${{flex: 1}}></div>
    ${body}
    <div style=${{flex: 1, background: 'var(--surface-2)'}}></div>
  </div>
`;

export const splitter = {
  name: 'Splitter',
  note: 'Resizes the pane beside it: drag, arrow keys, Home and End; double-click resets',
  states: {
    default: () =>
      between(html`
        <${Splitter} label="Resize widgets" controls="sidebar" value=${340} min=${SIDE.min} max=${SIDE.max} />
      `),
    dragging: () =>
      between(html`
        <${Splitter} label="Resize rail" value=${290} min=${RAIL.min} max=${RAIL.max} dragging />
      `),
  },
};
