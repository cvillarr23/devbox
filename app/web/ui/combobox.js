import {useEffect, useState} from 'preact/hooks';
import {html, cx} from './html.js';
import {Icon} from './icons.js';

// The option with the typed text marked.
function marked(option, q) {
  const i = option.toLowerCase().indexOf(q.toLowerCase());
  if (!q || i < 0) return option;
  return html`${option.slice(0, i)}<mark>${option.slice(i, i + q.length)}</mark>${option.slice(i + q.length)}`;
}

// Free text with suggestions, for open-ended or searchable lists such as a provider's models.
// Any typed value is valid; Enter takes the highlighted suggestion when there is one.
export function Combobox({id, value = '', options, onChange, placeholder, defaultOpen = false, limit = 6, ...aria}) {
  const [q, setQ] = useState(value);
  const [open, setOpen] = useState(defaultOpen);
  const [hi, setHi] = useState(0);
  useEffect(() => setQ(value), [value]);
  const matches = options.filter((o) => o.toLowerCase().includes(q.toLowerCase())).slice(0, limit);
  const choose = (v) => { setQ(v); setOpen(false); setHi(0); if (onChange) onChange(v); };
  const key = (e) => {
    if (e.key === 'ArrowDown') { setOpen(true); setHi(Math.min(hi + 1, matches.length - 1)); e.preventDefault(); }
    if (e.key === 'ArrowUp') { setHi(Math.max(hi - 1, 0)); e.preventDefault(); }
    if (e.key === 'Enter') { choose(open && matches[hi] ? matches[hi] : q); e.preventDefault(); }
    // An open list takes Escape for itself, so a dialog around it stays open.
    if (e.key === 'Escape' && open) { setOpen(false); e.preventDefault(); e.stopPropagation(); }
  };
  const lb = id + '-listbox';
  return html`<div class="dx-combo"><input id=${id} class="dx-input" role="combobox" aria-expanded=${String(open)} aria-controls=${lb} aria-autocomplete="list" ...${aria}
      aria-activedescendant=${open && matches.length ? `${lb}-${hi}` : undefined} value=${q} placeholder=${placeholder}
      onFocus=${() => setOpen(true)} onBlur=${() => setOpen(false)} onInput=${(e) => { setQ(e.target.value); setOpen(true); setHi(0); if (onChange) onChange(e.target.value); }} onKeyDown=${key}/>
    <span class="chev"><${Icon} n="chev"/></span>
    ${open && html`<div class="dx-listbox" role="listbox" id=${lb}>${matches.length
      ? matches.map((o, i) => html`<div key=${o} id=${`${lb}-${i}`} role="option" aria-selected=${String(i === hi)} class=${cx(i === hi && 'hi')} onMouseDown=${(e) => { e.preventDefault(); choose(o); }}>${marked(o, q)}</div>`)
      : html`<div class="none">No match. Press Enter to use “${q}” as typed.</div>`}</div>`}</div>`;
}
