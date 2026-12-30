// The Keymap section: the active bindings, the file's problems and the Reload button.
import {html, useState, Button} from 'devbox/ui';
import {useKeymap, keymapStore, platform} from '../palette/keymap-store.js';
import {formatChord} from '../palette/keymap.js';
import {HelpSheet} from '../palette/help.js';

function Problems({keymap}) {
  const notes = [...keymap.problems, ...keymap.warnings];
  return notes.map(
    (note, index) => html`
      <p class="dx-note ${note.kind === 'terminal' ? '' : 'err'}" role="status" key=${`${note.kind}-${index}`}>
        ${note.text}
      </p>
    `,
  );
}

function BindingGroups({keymap, isMac}) {
  const groups = new Map();
  for (const binding of keymap.bindings) {
    const title = binding.command.group || 'App';
    if (!groups.has(title)) groups.set(title, []);
    groups.get(title).push(binding);
  }
  return [...groups].map(
    ([title, bindings]) => html`
      <div class="keymap-group" key=${title}>
        <h3>${title}</h3>
        <table class="shortcut-help">
          <tbody>
            ${bindings.map(
              (binding) => html`
                <tr key=${binding.command.id}>
                  <th scope="row"><kbd>${formatChord(binding.chord, isMac)}</kbd></th>
                  <td>${binding.command.title}</td>
                </tr>
              `,
            )}
          </tbody>
        </table>
      </div>
    `,
  );
}

export function KeymapSection() {
  const {keymap, failure} = useKeymap();
  const [help, setHelp] = useState(false);
  return html`
    <p class="dx-note">Edit keymap.toml next to gateways.toml, then choose Reload.</p>
    <p class="dx-note">A bad entry keeps its default.</p>
    <${Problems} keymap=${keymap} />
    ${
      failure &&
      html`
        <p class="dx-note err" role="alert">The keymap couldn’t be read: ${String(failure)}</p>
      `
    }
    <div class="keymap-actions">
      <${Button} size="sm" onClick=${() => keymapStore.reload()}>Reload<//>
      <${Button} size="sm" variant="ghost" onClick=${() => setHelp(true)}>Keyboard shortcuts<//>
    </div>
    <${BindingGroups} keymap=${keymap} isMac=${platform} />
    ${
      help &&
      html`
        <${HelpSheet} keymap=${keymap} isMac=${platform} onClose=${() => setHelp(false)} />
      `
    }
  `;
}
