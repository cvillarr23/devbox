import {html} from './html.js';
import {Icon} from './icons.js';
import {safeUrl} from './safe-url.js';

// A row of links out of the dashboard, [{label, url}], each opening in a new tab. Renders nothing
// when no URL is http(s). `label` names the group.
export function ExternalLinks({links, label = 'Links'}) {
  const shown = (links || []).filter((l) => safeUrl(l.url));
  if (!shown.length) return null;
  return html`
    <nav class="dx-actions" aria-label=${label}>
      ${shown.map(
        (l) => html`
          <a key=${l.label} class="dx-btn sm" href=${l.url} target="_blank" rel="noopener noreferrer">
            <${Icon} n="ext" />
            ${l.label}
          </a>
        `,
      )}
    </nav>
  `;
}
