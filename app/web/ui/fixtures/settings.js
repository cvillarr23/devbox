import {useState} from 'preact/hooks';
import {html} from '../base/html.js';
import {Section} from '../containers/section.js';
import {SettingsShell, CategoryNav, ServiceList, ServiceRow} from '../containers/settings-shell.js';
import {SortableList, preview} from '../containers/sortable.js';
import {Field, Input, Seg, Switch} from '../base/fields.js';
import {List, Row} from '../containers/list.js';
import {Button} from '../base/button.js';
import {Badge} from '../base/badge.js';

const CATEGORIES = [
  {id: 'general', label: 'General', icon: 'sliders', summary: 'Workspace, sessions, child sessions'},
  {id: 'agents', label: 'Agents', icon: 'bot', summary: 'Claude, Codex, Pi'},
  {id: 'messages', label: 'Messages', icon: 'message', summary: 'Nudges, PM wake-ups, agent notices'},
  {id: 'integrations', label: 'Integrations', icon: 'plug', summary: 'GitHub, Jira, Vault, environments, peers'},
  {id: 'system', label: 'System', icon: 'wrench', summary: 'Updates, about, restart'},
];
const GROUPS = [
  {id: 'general', title: 'General'},
  {id: 'sessions', title: 'Sessions'},
  {id: 'child-sessions', title: 'Child sessions'},
];

const label = (title, key, source) => html`
  <span class="lbl">${title}</span>
  ${' '}
  <code class="key">${key}</code>
  ${' '}
  <${Badge} tone=${source === 'default' ? '' : 'accent'}>${source}<//>
`;
const general = () => html`
  <${Section} title="General" heading=${2}>
    <div data-key="general.workspace">
      <${Field}
        id="fx-workspace"
        label=${label('Workspace directory', 'general.workspace', 'default')}
        hint="Directory a new session starts in when none is given."
      >
        <${Input} id="fx-workspace" value="/workspace" />
      <//>
    </div>
    <div data-key="general.login_days">
      <${Field}
        id="fx-login"
        label=${label('Stay signed in for (days)', 'general.login_days', 'local.toml')}
        hint="Days the dashboard login cookie lasts; 0 until the browser quits."
      >
        <${Input} id="fx-login" type="number" value="30" />
      <//>
    </div>
  <//>
`;
const nav = (props) => html`
  <${CategoryNav} categories=${CATEGORIES} current="general" groups=${GROUPS} ...${props} />
`;
const note = html`
  <p class="dx-note">
    Each value shows where it comes from; changes are saved to${' '}
    <code>local.toml</code>
    ${' '}on this machine.
  </p>
`;

export const settingsShell = {
  name: 'Settings shell',
  note: "Categories on the left with the picked one's cards as jump links, its cards on the right; a phone shows the list, then one category with Back",
  states: {
    'a category': () => html`
      <${SettingsShell} detail nav=${nav()} title="General" header=${note}>${general()}<//>
    `,
    'filter active': () => html`
      <${SettingsShell} detail nav=${nav({filter: 'days', hits: {general: 1}})} title="Matches for “days”">
        <h2 class="hit-hd">General</h2>
        ${general()}
      <//>
    `,
    'restart pending': () => html`
      <${SettingsShell}
        detail
        nav=${nav()}
        title="General"
        header=${note}
        banner=${html`
          <span>
            Restart the gateway to apply${' '}
            <code>general.default_environment</code>
            .
          </span>
          <${Button} size="sm" variant="danger">Restart gateway<//>
        `}
      >
        ${general()}
      <//>
    `,
    'phone list (no category picked)': () => html`
      <${SettingsShell} nav=${nav({current: ''})} title="General">${general()}<//>
    `,
  },
};

const ENV_BODY = html`
  <div data-key="jira.base_url">
    <${Field}
      id="fx-jira"
      label=${label('Jira site', 'jira.base_url', 'local.toml')}
      hint="Jira keys link to it; without it they show as text."
    >
      <${Input} id="fx-jira" value="https://acme.atlassian.net" />
    <//>
  </div>
`;
const services = (open) => html`
  <${ServiceList} title="Connected services">
    <${ServiceRow}
      id="github"
      name="GitHub"
      icon="pr"
      status=${{text: 'Signed in', tone: 'done'}}
      summary="octocat · PR watcher on"
      open=${open === 'github'}
    >
      <p class="dx-note">Signed in with the gh CLI.</p>
    <//>
    <${ServiceRow}
      id="jira"
      name="Jira"
      icon="jira"
      status=${{text: 'Configured', tone: 'accent'}}
      summary="acme.atlassian.net"
      open=${open === 'jira'}
    >
      ${ENV_BODY}
    <//>
    <${ServiceRow}
      id="vault"
      name="Vault / OpenBao"
      icon="plug"
      status=${{text: 'Not set', tone: ''}}
      summary="Dashboard login and secrets"
    >
      <p class="dx-note">No address set.</p>
    <//>
    <${ServiceRow}
      id="peers"
      name="Peers"
      icon="globe"
      status=${{text: 'Coming soon', tone: ''}}
      summary="Pairing with other devbox gateways"
    />
  <//>
`;

const formOpen = () => html`
  <${ServiceList} title="Connected services">
    <${ServiceRow} id="providers" name="Model providers" icon="bot" summary="Named model endpoints" open>
      <p class="dx-note">Model services a session can use.</p>
      <${List}><${Row} title="Example provider" meta="built in" /><//>
      <div class="dx-actions">
        <${Button} size="sm">Edit<//>
        <${Button} size="sm" variant="danger">Remove<//>
        <${Button} size="sm" variant="danger" disabled>Remove<//>
      </div>
      <form>
        <${Field} id="fx-prov-id" label="Id" hint="Lowercase letters and digits">
          <${Input} id="fx-prov-id" value="example" />
        <//>
        <${Field} id="fx-prov-mode" label="Key">
          <${Seg} id="fx-prov-mode" label="Key" options=${['Reference', 'No key']} value="Reference" />
        <//>
        <div class="dx-actions">
          <${Button} variant="primary" type="submit">Save<//>
          <${Button}>Cancel<//>
        </div>
      </form>
    <//>
  <//>
`;

export const serviceList = {
  name: 'Service list',
  note: 'One row per agent CLI or outside service: status and summary on the row, its settings when opened; a row with nothing to set is not a button',
  states: {
    closed: () => services(''),
    'one open': () => services('jira'),
    'a form open': formOpen,
  },
};

const WIDGETS = [
  {id: 'needs', name: 'Needs me'},
  {id: 'activity', name: 'Activity'},
  {id: 'todo', name: 'Agent todo'},
  {id: 'notes', name: 'Notes'},
  {id: 'ports', name: 'Ports'},
  {id: 'acme-deploys', name: 'Deploys'},
];

function Sortable({arrows}) {
  const [items, setItems] = useState(WIDGETS);
  const row = (item) => html`
    <div style=${{display: 'flex', gap: '8px', alignItems: 'center'}}>
      <span style=${{flex: 1}}>
        <b>${item.name}</b>
        ${' '}
        <code class="key">${item.id}</code>
      </span>
      ${
        item.id === 'acme-deploys' &&
        html`
          <${Badge}>plugin<//>
        `
      }
      <${Switch} label=${'Show ' + item.name} checked=${item.id !== 'notes'} />
    </div>
  `;
  return html`
    <div class="dx-section">
      <${SortableList}
        label=${'Widget order' + (arrows ? '' : ' (phone)')}
        items=${items}
        arrows=${arrows}
        onMove=${(from, to) => setItems(preview(items, from, to))}
        render=${row}
      />
    </div>
  `;
}

export const sortable = {
  name: 'Sortable list',
  note: 'Drag a row by its handle, mouse or touch, or focus the handle and use the arrow keys; up and down buttons on a wide screen',
  states: {
    'with arrows': () => html`
      <${Sortable} arrows />
    `,
    'handle only': () => html`
      <${Sortable} arrows=${false} />
    `,
  },
};
