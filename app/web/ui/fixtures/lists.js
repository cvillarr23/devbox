import {useState} from 'preact/hooks';
import {html} from '../base/html.js';
import {Chip, FilterBar} from '../base/chip.js';
import {List, Row, Check} from '../containers/list.js';
import {Section, Stack} from '../containers/section.js';
import {Badge, Kind, Time} from '../base/badge.js';
import {Progress} from '../base/progress.js';
import {Icon} from '../base/icons.js';
import {Cmd} from '../base/cmd.js';
import {Button} from '../base/button.js';
import {HOSTILE} from './data.js';

const OPTIONS = [
  {value: 'curated', label: 'Curated'},
  {value: 'all', label: 'All'},
  {value: 'decision', label: 'Decisions', count: 3},
];

function FilterDemo({initial = 'curated', system = false}) {
  const [value, setValue] = useState(initial);
  const [sys, setSys] = useState(system);
  return html`
    <div class="dx-section">
      <${FilterBar}
        label="Activity filter"
        value=${value}
        onChange=${setValue}
        options=${OPTIONS}
        trailing=${html`
          <${Chip} icon="pulse" pressed=${sys} onClick=${() => setSys(!sys)}>System<//>
        `}
      />
    </div>
  `;
}

function NeedRow({kind, text, age, done, cmd, src = 'agent'}) {
  const [on, setOn] = useState(!!done);
  return html`
    <${Row}
      done=${on}
      lead=${html`
        <${Check} checked=${on} label=${'Done: ' + text} onChange=${setOn} />
      `}
      title=${text}
      meta=${html`
        <${Kind} k=${kind} />
        <span>${src}</span>
        ${
          cmd &&
          html`
            <${Cmd} text=${cmd} />
          `
        }
      `}
      trail=${html`
        <${Time} t=${age} />
      `}
    />
  `;
}

const activity = (k, icon, text, who, t) => html`
  <${Row}
    lead=${html`
      <span class=${'k-' + k}><${Icon} n=${icon} /></span>
    `}
    title=${text}
    meta=${html`
      <${Kind} k=${k} />
      <span>${who}</span>
    `}
    trail=${html`
      <${Time} t=${t} />
    `}
  />
`;

export const chip = {
  name: 'Chips and filter bar',
  note: 'Single-select chips plus a separate toggle chip',
  states: {
    default: () => html`
      <${FilterDemo} />
    `,
    'system on': () => html`
      <${FilterDemo} initial="decision" system />
    `,
  },
};

export const row = {
  name: 'List and row',
  note: 'One anatomy: lead column, title, meta line starting with the kind, time in the trail',
  states: {
    needs: () => html`
      <div class="dx-section">
        <${List}>
          <${NeedRow} kind="check" text="Check the Needs-me tab at phone width" age="4m" />
          <${NeedRow}
            kind="do"
            text="Restart the gateway to load the new widget"
            cmd="devbox upgrade --restart"
            age="22m"
          />
          <${NeedRow} kind="decide" text="Should merged items keep the oldest text?" src="you" age="1h" done />
        <//>
      </div>
    `,
    activity: () => html`
      <div class="dx-section">
        <${List}>
          ${activity('decision', 'split', 'Done items fold under “3 done” so the open list fits a phone', 'you', '10:12')}
          ${activity('merged', 'merged', 'Merged web#410 Rendered notes', 'PR watcher', '09:12')}
        <//>
      </div>
    `,
    clickable: () => html`
      <div class="dx-section">
        <${List}>
          <${Row}
            onClick=${() => {}}
            lead=${html`
              <${Icon} n="terminal" />
            `}
            title="Open terminal"
            trail=${html`
              <${Icon} n="right" />
            `}
          />
        <//>
      </div>
    `,
    'long and hostile text': () => html`
      <div class="dx-section">
        <${List}>
          <${Row}
            lead=${html`
              <${Check} label="Done" />
            `}
            title=${HOSTILE + ' ' + 'x'.repeat(120)}
            meta=${html`
              <${Kind} k="note" />
            `}
          />
        <//>
      </div>
    `,
  },
};

export const section = {
  name: 'Section (widget shell)',
  note: 'Open and folded; a folded section is one row tall and its title lines up with row text',
  states: {
    stack: () => html`
      <${Stack}>
        <${Section}
          title="Needs me"
          badge=${html`
            <${Badge} tone="waiting" icon="flag">2<//>
          `}
        >
          <${List}><${NeedRow} kind="check" text="Check the Needs-me tab at phone width" age="4m" /><//>
        <//>
        <${Section}
          title="Activity"
          defaultOpen=${false}
          badge=${html`
            <${Badge}>8<//>
          `}
        />
        <${Section}
          title="Agent todo"
          defaultOpen=${false}
          badge=${html`
            <div style=${{width: '110px'}}><${Progress} done=${3} total=${7} thin /></div>
          `}
        />
        <${Section}
          title="Notes"
          defaultOpen=${false}
          badge=${html`
            <${Button} size="sm" variant="ghost">Edit<//>
          `}
        />
      <//>
    `,
    controlled: () => html`
      <${Section} title="Controlled, folded" open=${false} onToggle=${() => {}}><p>Hidden</p><//>
    `,
    'as heading': () => html`
      <${Section}
        title="Needs me"
        heading=${2}
        badge=${html`
          <${Badge} tone="waiting">3 open<//>
        `}
      >
        <${List}><${NeedRow} kind="do" text="Put the API key in the vault" age="2m" /><//>
      <//>
    `,
  },
};
