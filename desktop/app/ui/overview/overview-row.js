// The Overview destination at the top of the sidebar.
import {html, RailRow} from 'devbox/ui';

export function OverviewRow({current, onClick}) {
  return html`
    <${RailRow} title="Overview" current=${current} onClick=${onClick} />
  `;
}
