import {html} from '../base/html.js';
import {ReportDialog} from '../app/report-dialog.js';
import {TOO_LONG, initialState} from '../app/report-model.js';
import {UpdateBanner} from '../app/update-banner.js';
import {describe} from '../app/update-model.js';
import {HOSTILE} from './data.js';

const noop = () => {};
const BODY = '## devbox report\n\nversion: 0.31.5 (docker)\ndoctor: ok\nenvironments: local, staging';
const preview = (extra) => ({body: BODY, url: 'https://github.com/acme/web/issues/new', full: null, ...extra});
const dialog = (props) => html`
  <${ReportDialog}
    state=${initialState()}
    preview=${null}
    note=""
    onSection=${noop}
    onNames=${noop}
    onTitle=${noop}
    onSubmit=${noop}
    onClose=${noop}
    ...${props}
  />
`;

export const report = {
  name: 'Report a problem',
  note: 'Review the redacted report, then open a prefilled GitHub issue; nothing is sent until the user submits on GitHub',
  states: {
    building: () => dialog({note: 'Building the report…'}),
    ready: () => dialog({preview: preview()}),
    'one session': () => dialog({state: initialState('api-214'), preview: preview()}),
    'too long for a link': () => dialog({preview: preview({full: BODY + '\n...'}), note: TOO_LONG}),
    error: () => dialog({note: 'Could not build the report'}),
  },
};

const status = (extra = {}) => ({
  current: '0.31.4',
  available: true,
  kind: 'docker',
  latest: {
    version: '0.31.5',
    notes: '## Fixes\n- the graph keeps its zoom',
    url: 'https://example.com/releases/v0.31.5',
    verified: true,
  },
  instructions: {
    text: 'Pull the new image.',
    commands: ['docker compose pull && docker compose up -d'],
    checkout: ['git checkout v0.31.5'],
  },
  ...extra,
});
const banner = (s) => html`
  <${UpdateBanner} d=${describe(s)} />
`;

export const updateBanner = {
  name: 'Update banner',
  note: 'A newer release, on the home page and under Settings › Updates; Later hides that minor for a week',
  states: {
    available: () => banner(status()),
    'native: update now': () =>
      banner(
        status({
          kind: 'native',
          safe: {ok: false, reason: 'api-214 is working'},
          instructions: {text: 'Update now runs the installer.'},
        }),
      ),
    'native: unverified': () =>
      banner(status({kind: 'native', latest: {version: '0.31.5', verified: false}, instructions: {}})),
    running: () => banner(status({running: true})),
    'rolled back': () =>
      banner({
        available: false,
        last_result: {state: 'rolled_back', from: 'v0.31.4', to: 'v0.31.5', error: 'no /healthz'},
      }),
    hostile: () => banner(status({latest: {version: '0.31.5', notes: HOSTILE, url: 'javascript:alert(1)'}})),
  },
};
