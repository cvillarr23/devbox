import {useEffect, useState} from 'preact/hooks';
import {html, cx} from './html.js';
import {Button} from './button.js';
import {Icon} from './icons.js';

// One line by default ("Nothing needs you right now."); big adds a bold title and a hint.
export function Empty({title, hint, action, big, err}) {
  if (!big)
    return html`
      <div class=${cx('dx-empty', err && 'err')}>
        <span class="grow">${title}</span>
        ${action}
      </div>
    `;
  return html`
    <div class=${cx('dx-empty big', err && 'err')}>
      <b>${title}</b>
      ${
        hint &&
        html`
          <span>${hint}</span>
        `
      }${action}
    </div>
  `;
}

// A load error with a countdown retry: "502: Could not load events" [Retry in 10s].
export function ErrorRetry({text, every = 10, onRetry}) {
  const [left, setLeft] = useState(every);
  const retry = () => {
    setLeft(every);
    if (onRetry) onRetry();
  };
  useEffect(() => {
    const t = setInterval(() => setLeft((s) => s - 1), 1000);
    return () => clearInterval(t);
  }, []);
  useEffect(() => {
    if (left <= 0) retry();
  }, [left]);
  return html`
    <${Empty}
      err
      title=${html`
        <${Icon} n="alert" />
        ${' '}${text}
      `}
      action=${html`
        <${Button} size="sm" icon="refresh" onClick=${retry}>Retry in ${Math.max(left, 1)}s<//>
      `}
    />
  `;
}

const WIDTHS = [88, 64, 76, 52];

export function Loading({rows = 3}) {
  return html`
    <div class="dx-skel" role="status" aria-label="Loading">
      ${Array.from(
        {length: rows},
        (_, i) => html`
          <i style=${{width: WIDTHS[i % 4] + '%'}}></i>
        `,
      )}
    </div>
  `;
}
