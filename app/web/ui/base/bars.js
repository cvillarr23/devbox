import {html} from './html.js';

// One-series bar charts for magnitudes, in the accent colour. The value is always written out as
// text beside or under the bars, so a bar's length is never the only way to read it.

const share = (value, max) => (max > 0 ? Math.max(0, Math.min(100, (100 * value) / max)) : 0);
const largest = (rows) => rows.reduce((m, r) => Math.max(m, r.value || 0), 0);

// A captioned list of horizontal bars: rows [{label, value, display, hint?}], longest bar at MAX (the
// largest value by default). display is the value as text; hint is a muted line under the label.
export function BarList({label, rows, max, empty = 'Nothing yet.'}) {
  const top = max == null ? largest(rows || []) : max;
  return html`
    <figure class="dx-bars">
      <figcaption>${label}</figcaption>
      ${
        rows && rows.length
          ? html`
              <ul>
                ${rows.map(
                  (r) => html`
                    <li key=${r.label}>
                      <span class="nm">
                        ${r.label}${
                          r.hint &&
                          html`
                            <small>${r.hint}</small>
                          `
                        }
                      </span>
                      <span class="track" aria-hidden="true">
                        <span class="fill" style=${{width: share(r.value, top) + '%'}}></span>
                      </span>
                      <span class="v">${r.display}</span>
                    </li>
                  `,
                )}
              </ul>
            `
          : html`
              <p class="none">${empty}</p>
            `
      }
    </figure>
  `;
}

// One column per day, oldest first: days [{day, label, value, display, open?}]. An open day (its numbers
// can still grow) has a hatched bar and "still open" in its title and in the table. The columns are drawn for the
// eye, with each day's value on hover; a table under them holds every day for screen readers.
export function DayBars({label, days, unit = ''}) {
  if (!days || !days.length)
    return html`
      <figure class="dx-daybars">
        <figcaption>${label}</figcaption>
        <p class="none">No days.</p>
      </figure>
    `;
  const top = largest(days);
  const peak = days.find((d) => d.value === top);
  return html`
    <figure class="dx-daybars">
      <figcaption>
        ${label}${
          top > 0 &&
          html`
            ${' '}
            <span class="peak">peak ${peak.display}${unit} on ${peak.label}</span>
          `
        }
      </figcaption>
      <div class="plot" aria-hidden="true">
        ${days.map(
          (d) => html`
            <span
              key=${d.day}
              class=${d.open ? 'col open' : 'col'}
              title=${`${d.label}: ${d.display}${unit}${d.open ? ' (still open)' : ''}`}
            >
              ${
                d.value > 0 &&
                html`
                  <span class="bar" style=${{height: Math.max(2, share(d.value, top)) + '%'}}></span>
                `
              }
            </span>
          `,
        )}
      </div>
      <div class="axis" aria-hidden="true">
        <span>${days[0].label}</span>
        ${
          days.length > 1 &&
          html`
            <span>${days[days.length - 1].label}</span>
          `
        }
      </div>
      <table class="dx-sr">
        <caption>${label}</caption>
        <thead>
          <tr>
            <th scope="col">Day</th>
            <th scope="col">Value</th>
          </tr>
        </thead>
        <tbody>
          ${days.map(
            (d) => html`
              <tr key=${d.day}>
                <th scope="row">${d.label}</th>
                <td>${d.display}${unit}${d.open ? ' (still open)' : ''}</td>
              </tr>
            `,
          )}
        </tbody>
      </table>
    </figure>
  `;
}
