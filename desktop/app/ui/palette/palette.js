// The command palette and session switcher overlays. Both use the pure models in palette-model.js.
import {html, Input, Modal, Overlay, useEffect, useMemo, useState} from 'devbox/ui';
import {formatChord} from './keymap.js';
import {rankPalette, rankSessions} from './palette-model.js';

const isMacEvent = (event, isMac) => (isMac ? event.metaKey : event.ctrlKey);

const keyOf = (keymap, command, isMac) => {
  const binding = keymap?.byId?.get(command.id);
  return binding ? formatChord(binding.chord, isMac) : '';
};

function PaletteOption({id, selected, label, meta, keys, onPick, onHover}) {
  return html`
    <li
      id=${id}
      class=${`palette-option${selected ? ' selected' : ''}`}
      role="option"
      aria-selected=${selected}
      onMouseDown=${(event) => event.preventDefault()}
      onMouseMove=${onHover}
      onClick=${onPick}
    >
      <span class="palette-label">${label}</span>
      ${
        meta &&
        html`
          <span class="palette-meta">${meta}</span>
        `
      }
      ${
        keys &&
        html`
          <kbd class="palette-keys">${keys}</kbd>
        `
      }
    </li>
  `;
}

function PaletteModal({title, placeholder, query, onQuery, results, onRun, onPickSession, isMac, keymap, empty}) {
  const [selected, setSelected] = useState(0);
  const active = Math.min(selected, Math.max(0, results.length - 1));
  useEffect(() => {
    document.getElementById('palette-search')?.focus();
  }, []);
  useEffect(() => {
    document.getElementById(`palette-option-${active}`)?.scrollIntoView?.({block: 'nearest'});
  }, [active]);
  const handleInput = (value) => {
    setSelected(0);
    onQuery(value);
  };
  const pick = (item, split = false) => {
    if (!item) return;
    const action = item.kind === 'command' ? () => onRun(item.command.id) : () => onPickSession(item.session, split);
    // Close first: the overlay restores focus on unmount, and the action may move focus itself.
    onQuery(null);
    setTimeout(action, 0);
  };
  const onKeyDown = (event) => {
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      setSelected(results.length ? (active + 1) % results.length : 0);
      return;
    }
    if (event.key === 'ArrowUp') {
      event.preventDefault();
      setSelected(results.length ? (active - 1 + results.length) % results.length : 0);
      return;
    }
    if (event.key === 'Enter') {
      event.preventDefault();
      pick(results[active], isMacEvent(event, isMac));
    }
  };
  const optionId = (index) => `palette-option-${index}`;
  return html`
    <${Overlay} onClose=${() => onQuery(null)}>
      <${Modal} title=${title} onClose=${() => onQuery(null)}>
        <${Input}
          id="palette-search"
          label=${placeholder}
          placeholder=${placeholder}
          value=${query}
          onInput=${handleInput}
          onKeyDown=${onKeyDown}
          autocomplete="off"
          autocapitalize="off"
          spellcheck=${false}
          aria-controls="palette-results"
          aria-activedescendant=${results.length ? optionId(active) : undefined}
        />
        <ul id="palette-results" class="palette-results" role="listbox" aria-label=${`${title} results`}>
          ${
            results.length
              ? results.map((item, index) => {
                  const command = item.kind === 'command';
                  const name = command ? item.command.title : item.session.title || item.session.name;
                  const meta = command ? item.command.group : item.session.gatewayLabel || item.session.gateway;
                  const keys = command ? keyOf(keymap, item.command, isMac) : '';
                  return html`
                    <${PaletteOption}
                      key=${command ? `c:${item.command.id}` : `s:${item.session.gateway}:${item.session.uid}`}
                      id=${optionId(index)}
                      selected=${index === active}
                      label=${name}
                      meta=${meta}
                      keys=${keys}
                      onPick=${() => pick(item, false)}
                      onHover=${() => setSelected(index)}
                    />
                  `;
                })
              : html`
                  <li class="palette-empty" role="presentation">${empty}</li>
                `
          }
        </ul>
      <//>
    <//>
  `;
}

export function CommandPalette({commands, sessions, onRun, onPickSession, onClose, isMac, keymap}) {
  const [query, setQuery] = useState('');
  const results = useMemo(() => rankPalette(query, commands, sessions), [query, commands, sessions]);
  return html`
    <${PaletteModal}
      title="Command palette"
      placeholder="Search commands and sessions"
      query=${query}
      onQuery=${(value) => (value === null ? onClose() : setQuery(value))}
      results=${results}
      onRun=${onRun}
      onPickSession=${onPickSession}
      isMac=${isMac}
      keymap=${keymap}
      empty="No commands or sessions match."
    />
  `;
}

export function SessionSwitcher({sessions, onPickSession, onClose, isMac}) {
  const [query, setQuery] = useState('');
  const results = useMemo(
    () => rankSessions(sessions, query).map((session) => ({kind: 'session', session})),
    [query, sessions],
  );
  return html`
    <${PaletteModal}
      title="Session switcher"
      placeholder="Search sessions"
      query=${query}
      onQuery=${(value) => (value === null ? onClose() : setQuery(value))}
      results=${results}
      onRun=${() => {}}
      onPickSession=${onPickSession}
      isMac=${isMac}
      empty="No sessions match."
    />
  `;
}
