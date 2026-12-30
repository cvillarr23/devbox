// The shortcuts help sheet: the active bindings from the keymap, grouped like the command table.
import {html, Modal, Overlay} from 'devbox/ui';
import {helpGroups} from './keymap.js';

function Group({group}) {
  return html`
    <section class="shortcut-group" key=${group.title}>
      <h3>${group.title}</h3>
      <table class="shortcut-help">
        <tbody>
          ${group.rows.map(
            (row) => html`
              <tr key=${row.id}>
                <th scope="row"><kbd>${row.keys}</kbd></th>
                <td>${row.title}</td>
              </tr>
            `,
          )}
        </tbody>
      </table>
    </section>
  `;
}

/** KEYMAP is the effective keymap; ISMAC formats its chords for this computer. */
export function HelpSheet({keymap, isMac, onClose}) {
  return html`
    <${Overlay} onClose=${onClose}>
      <${Modal}
        title="Keyboard shortcuts"
        sub="Bindings from keymap.toml and the app’s defaults."
        onClose=${onClose}
        scroll
      >
        <div class="shortcut-groups">
          ${helpGroups(keymap, isMac).map(
            (group) => html`
              <${Group} key=${group.title} group=${group} />
            `,
          )}
        </div>
      <//>
    <//>
  `;
}
