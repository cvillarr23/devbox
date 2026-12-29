// The sessions that need the user, pinned over the tree.
import {html, LevelDot, RailGroup, RailRow, registry} from 'devbox/ui';

function Meta({label, node, now}) {
  const Reason = registry.get('attention-reason');
  return html`
    <${Reason} att=${node.attention} now=${now} />
    <span class="sidebar-cut" title=${label}>${label}</span>
  `;
}

/** WAITING is sidebar-model's `needsYou`; OPENKEY is the `keyOf` the session in the pane. */
export function NeedsYou({waiting, openKey, now, onOpen}) {
  if (!waiting.length) return null;
  return html`
    <${RailGroup} label="Needs you" count=${waiting.length}>
      ${waiting.map(
        ({key, gateway, label, node}) => html`
          <${RailRow}
            key=${key}
            lead=${html`
              <${LevelDot} level="needs" />
            `}
            title=${node.title || node.name}
            hint=${node.title ? `${node.title} (${node.name})` : node.name}
            current=${key === openKey}
            meta=${html`
              <${Meta} label=${label} node=${node} now=${now} />
            `}
            onClick=${() => onOpen({gateway, uid: node.uid})}
          />
        `,
      )}
    <//>
  `;
}
