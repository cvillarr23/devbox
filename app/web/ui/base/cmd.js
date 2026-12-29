import {useEffect, useRef, useState} from 'preact/hooks';
import {html} from './html.js';
import {IconButton} from './button.js';

// Copies TEXT; resolves true only when it really landed on the clipboard. The textarea fallback
// covers origins where navigator.clipboard is missing (plain http on a LAN address).
export async function copyText(text) {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {}
  }
  const t = document.createElement('textarea');
  t.value = text;
  document.body.append(t);
  t.select();
  try {
    return document.execCommand('copy');
  } catch {
    return false;
  } finally {
    t.remove();
  }
}

// A command someone may copy, with a copy button sized to the field. LABEL names the copy button.
export function Cmd({text, label = 'Copy command'}) {
  const [copied, setCopied] = useState(false);
  const timer = useRef(null);
  useEffect(() => () => clearTimeout(timer.current), []);
  const copy = async () => {
    if (!(await copyText(text))) return;
    setCopied(true);
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setCopied(false), 1200);
  };
  return html`
    <span class="dx-cmd">
      <code>${text}</code>
      <${IconButton}
        icon=${copied ? 'check' : 'copy'}
        ok=${copied}
        label=${copied ? 'Copied' : label}
        onClick=${copy}
      />
    </span>
  `;
}
