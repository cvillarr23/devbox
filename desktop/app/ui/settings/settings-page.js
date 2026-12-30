// The app's Settings page: a section list on the left and the picked section on the right.
import {html, useEffect, useRef, Button, SettingsShell, Section, Stack} from 'devbox/ui';
import {POPUP_SELECTOR} from './open.js';
import {sections} from './sections.js';

function SectionNav({current, onSection}) {
  return html`
    <nav class="settings-nav" aria-label="Settings sections">
      <${Stack}>
        ${sections.map(
          (section) => html`
            <${Button}
              key=${section.id}
              variant=${section.id === current ? 'primary' : 'ghost'}
              aria-current=${section.id === current ? 'page' : undefined}
              onClick=${() => onSection(section.id)}
            >
              ${section.title}
            <//>
          `,
        )}
      <//>
    </nav>
  `;
}

function useEscape(onClose) {
  useEffect(() => {
    const onKey = (event) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      // A dialog or an open menu takes its own Escape first.
      if (event.target.closest?.(POPUP_SELECTOR)) return;
      if (document.querySelector('[aria-modal="true"], dialog[open]')) return;
      onClose();
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [onClose]);
}

function useInitialFocus() {
  const root = useRef(null);
  useEffect(() => {
    const back = root.current && root.current.querySelector('[data-settings-back]');
    if (back) back.focus();
  }, []);
  return root;
}

/** SECTION is the open section's id. ONCLOSE leaves the page; ONSECTION picks another section. */
export function SettingsPage({section, onSection, onClose, overview, onOpenGateway}) {
  const current = sections.find((candidate) => candidate.id === section) || sections[0];
  const root = useInitialFocus();
  useEscape(onClose);
  const back = html`
    <div class="settings-back">
      <${Button} icon="left" variant="ghost" data-settings-back onClick=${onClose}>Back<//>
    </div>
  `;
  return html`
    <div class="settings-page" ref=${root}>
      <${SettingsShell}
        nav=${html`
          <${SectionNav} current=${current.id} onSection=${onSection} />
        `}
        title="Settings"
        header=${back}
        backHref=${null}
      >
        <${Section} title=${current.title} heading=${2}>
          <${current.Section} overview=${overview} onOpenGateway=${onOpenGateway} />
        <//>
      <//>
    </div>
  `;
}
