import {html} from '../base/html.js';
import {PortsList} from '../widgets/ports/ports.js';
import {HOSTILE} from './data.js';

const port = (number, extra = {}) => ({
  port: number,
  address: '127.0.0.1',
  command: 'node server.js',
  scope: 'loopback',
  preview: {path: `/preview/api-214/${number}`},
  ...extra,
});
const PORTS = [
  port(3000),
  port(8123, {
    address: '0.0.0.0',
    scope: 'all',
    command: 'python -m http.server 8123 --directory ./acme/web/dist --bind 0.0.0.0',
  }),
];
const ON = {enabled: true, reason: ''};
const OFF = {enabled: false, reason: 'No preview ports are set (DEVBOX_PREVIEW_PORTS)'};

const Demo = ({ports = PORTS, previews = ON, chrome = true, ...rest}) => html`
  <div class="dx-section">
    <${PortsList}
      ports=${ports}
      previews=${previews}
      chrome=${chrome}
      onRetry=${() => {}}
      onChrome=${() => {}}
      ...${rest}
    />
  </div>
`;

export const ports = {
  name: 'Ports',
  note: "The sidebar widget: what the session's processes listen on",
  states: {
    listening: () => html`
      <${Demo} />
    `,
    'opening in Chrome': () => html`
      <${Demo} opening=${3000} />
    `,
    opened: () => html`
      <${Demo} status="Opened port 3000 in devbox's Chrome. See it under Browser." />
    `,
    'one port not previewable': () => html`
      <${Demo}
        ports=${[port(5173, {address: '::1', preview: {reason: 'The forward to a remote target reaches only 127.0.0.1'}})]}
      />
    `,
    'previews off': () => html`
      <${Demo} previews=${OFF} ports=${PORTS.map((p) => ({...p, preview: {reason: OFF.reason}}))} />
    `,
    empty: () => html`
      <${Demo} ports=${[]} />
    `,
    unknown: () => html`
      <${Demo} ports=${null} />
    `,
    loading: () => html`
      <div class="dx-section"><${PortsList} /></div>
    `,
    error: () => html`
      <div class="dx-section"><${PortsList} error="Could not load ports: 502" onRetry=${() => {}} /></div>
    `,
    'hostile text': () => html`
      <${Demo} ports=${[port(3000, {command: HOSTILE, address: '127.0.0.1'})]} />
    `,
  },
};
