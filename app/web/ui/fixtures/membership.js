import {html} from '../base/html.js';
import {AdoptPicker, MembershipRequests} from '../session/membership.js';
import {HOSTILE} from './data.js';

const noop = () => {};
const OPTIONS = [
  {value: 'api-214', label: 'api-214'},
  {value: 'web-412', label: 'web-412 (now under pm-billing)'},
  {value: 'docs-9', label: 'docs-9 (parent ended)'},
];
const picker = (props) => html`
  <${AdoptPicker}
    title="Adopt a session under pm-web"
    options=${OPTIONS}
    value="api-214"
    onSelect=${noop}
    onAdopt=${noop}
    onClose=${noop}
    ...${props}
  />
`;

export const adoptPicker = {
  name: 'Adopt picker',
  note: 'Puts a session under a PM; each choice is confirmed before it is sent',
  states: {
    options: () => picker(),
    'none to choose': () => picker({options: [], value: ''}),
    error: () => picker({error: 'api-214 is already a child of pm-web'}),
  },
};

const requests = (list) => html`
  <${MembershipRequests} pm="pm-web" requests=${list} onAnswer=${noop} />
`;

export const membershipRequests = {
  name: 'Membership requests',
  note: "Adoption requests on a PM's page, above its rail; Accept is confirmed first",
  states: {
    'child asks': () => requests([{id: 'r1', direction: 'child', child: 'api-214'}]),
    'PM wants to adopt': () => requests([{id: 'r2', direction: 'pm', child: 'web-412'}]),
    'long names': () =>
      requests([
        {id: 'r3', direction: 'child', child: 'billing-hotfix-for-the-quarterly-invoice-export-' + 'x'.repeat(30)},
      ]),
    hostile: () => requests([{id: 'r4', direction: 'child', child: HOSTILE}]),
  },
};
