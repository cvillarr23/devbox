import {html, cx} from './html.js';

// Agent todo progress: done of total, optionally blocked steps (a count, or true for one) shown in red.
// tone (waiting | bad) colours a bar where full is no success, such as spend against a limit; text is its value in words.
export function Progress({done, total, blocked, thin, label = true, name = 'Agent todo', tone, text}) {
  const pct = total ? Math.round((done / total) * 100) : 0;
  return html`
    <div
      class=${cx('dx-progress', thin && 'thin', tone || (done === total && total > 0 && 'done'))}
      role="progressbar"
      aria-valuemin="0"
      aria-valuemax=${total}
      aria-valuenow=${done}
      aria-valuetext=${text}
      aria-label=${name}
    >
      <span class="track">
        <span class="fill" style=${{width: pct + '%'}}></span>
        ${
          blocked && total > 0
            ? html`
                <span
                  class="fill blocked"
                  style=${{width: (100 * Math.min(blocked === true ? 1 : blocked, total)) / total + '%'}}
                ></span>
              `
            : null
        }
      </span>
      ${
        label &&
        html`
          <span class="lbl">${done}/${total}</span>
        `
      }
    </div>
  `;
}
