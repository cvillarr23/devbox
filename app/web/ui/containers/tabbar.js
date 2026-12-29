// The phone's bottom tab bar: equal tabs, each an icon over its label, with a count where something
// waits. It renders the buttons only; the page's own <nav> holds them and sets where the bar sits.
import {html, cx} from '../base/html.js';
import {Icon} from '../base/icons.js';

// tabs: [{id, label, icon, count?, tone?: waiting|accent}]; active: the current tab's id; onPick(id).
export function TabBar({tabs, active, onPick}) {
  return tabs.map(
    (t) => html`
      <button
        type="button"
        key=${t.id}
        class="dx-tab"
        data-tab=${t.id}
        aria-current=${t.id === active ? 'page' : undefined}
        onClick=${() => onPick && onPick(t.id)}
      >
        <${Icon} n=${t.icon} />
        <span>${t.label}</span>
        ${
          t.count
            ? html`
                <span class=${cx('n', t.tone || 'waiting')}>
                  <span class="dx-sr">${' '}</span>
                  ${t.count}
                </span>
              `
            : null
        }
      </button>
    `,
  );
}
