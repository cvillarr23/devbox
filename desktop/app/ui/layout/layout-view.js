// The main area's panes: the tabs and the current tab's splits.
import {html} from 'devbox/ui';
import {PaneGrid} from './pane-grid.js';
import {TabStrip} from './tab-strip.js';

/** PANES is `useWindowLayout`'s. It stays in the page while hidden, so that its terminals stay connected. */
export function LayoutView({panes, gateways, opened, messages, onToggleMessages, onOpenSettings}) {
  const {layout, kept, problem, shown, welcome, apply, drop, choose, grab} = panes;
  if (!layout) return null;
  const visible = shown && !welcome;
  return html`
    <div class="layout" hidden=${!visible}>
      ${
        problem &&
        html`
          <div class="layout-problem" role="alert">${problem}</div>
        `
      }
      <${TabStrip} layout=${layout} apply=${apply} />
      <${PaneGrid}
        layout=${layout}
        kept=${kept}
        gateways=${gateways}
        shown=${visible}
        apply=${apply}
        drop=${drop}
        onChoose=${choose}
        grab=${grab}
        opened=${opened}
        messages=${messages}
        onToggleMessages=${onToggleMessages}
        onOpenSettings=${onOpenSettings}
      />
    </div>
  `;
}
