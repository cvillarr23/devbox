import {html} from '../base/html.js';
import {LinksSection} from '../terminal/browser-panel.js';
import {HOSTILE} from './data.js';

const noop = () => {};
const link = (id, url) => ({id, url, status: 'pending', can_claim: true});
const section = (links) => html`<${LinksSection} links=${links} onOpen=${noop}/>`;

export const links = {name: 'Links from agents', note: 'Links an agent asked this viewer to open, above the session page widgets; each opens in a new tab', states: {
  pending: () => section([link('l1', 'https://github.com/acme/web/pull/412'), link('l2', 'https://acme.atlassian.net/browse/JIRA-214')]),
  empty: () => section([]),
  'long url': () => section([link('l1', 'https://example.com/a/very/long/path/that/keeps/going/' + 'segment/'.repeat(12) + '?query=' + 'x'.repeat(80))]),
  hostile: () => section([link('l1', HOSTILE)]),
}};
