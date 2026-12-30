// The window's tabs, over the panes.
import {html, Button, IconButton} from 'devbox/ui';
import {paneById} from './layout-tree.js';
import {closeTab, newTab, showTab} from './layout-model.js';

/** A tab is called after what its focused pane shows. */
function nameOf(tab) {
  const pane = paneById(tab.root, tab.focus);
  return pane?.browser ? 'Browser' : pane?.session?.title || 'Empty';
}

export function TabStrip({layout, apply}) {
  return html`
    <div class="tab-strip" role="group" aria-label="Tabs">
      ${layout.tabs.map(
        (tab) => html`
          <span class="tab" key=${tab.id} data-drop-tab=${tab.id}>
            <${Button}
              size="sm"
              variant=${tab.id === layout.current ? 'primary' : 'ghost'}
              aria-current=${tab.id === layout.current ? 'page' : undefined}
              onClick=${() => apply((before) => showTab(before, tab.id))}
            >
              <span class="tab-name">${nameOf(tab)}</span>
            <//>
            ${
              layout.tabs.length > 1 &&
              html`
                <${IconButton}
                  icon="x"
                  label=${`Close tab ${nameOf(tab)}`}
                  onClick=${() => apply((before) => closeTab(before, tab.id))}
                />
              `
            }
          </span>
        `,
      )}
      <${IconButton} icon="plus" label="New tab" onClick=${() => apply((before) => newTab(before))} />
    </div>
  `;
}
