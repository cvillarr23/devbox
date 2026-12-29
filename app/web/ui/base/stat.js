import {html} from './html.js';

// Headline numbers: a StatGroup is a description list that wraps its Stat tiles onto as many rows as
// the width needs. A Stat is {label, value, hint?}, and only goes inside a StatGroup.
export function StatGroup({label, children}) {
  return html`
    <dl class="dx-stats" aria-label=${label}>${children}</dl>
  `;
}

export function Stat({label, value, hint}) {
  return html`
    <div class="dx-stat">
      <dt>${label}</dt>
      <dd class="val">${value}</dd>
      ${
        hint &&
        html`
          <dd class="hint">${hint}</dd>
        `
      }
    </div>
  `;
}
