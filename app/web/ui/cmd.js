import {useEffect, useRef, useState} from 'preact/hooks';
import {html} from './html.js';
import {IconButton} from './button.js';

// A command someone may copy, with a copy button sized to the field.
export function Cmd({text}) {
  const [copied, setCopied] = useState(false);
  const timer = useRef(null);
  useEffect(() => () => clearTimeout(timer.current), []);
  const copy = () => {
    try { navigator.clipboard.writeText(text).catch(() => {}); } catch {}
    setCopied(true);
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setCopied(false), 1200);
  };
  return html`<span class="dx-cmd"><code>${text}</code><${IconButton} icon=${copied ? 'check' : 'copy'} ok=${copied} label=${copied ? 'Copied' : 'Copy command'} onClick=${copy}/></span>`;
}
