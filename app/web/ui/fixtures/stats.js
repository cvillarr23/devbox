import {html} from '../base/html.js';
import {Stat, StatGroup} from '../base/stat.js';
import {BarList, DayBars} from '../base/bars.js';
import {HOSTILE} from './data.js';

// Days from 2026-12-01, so the labels stay fixed.
const day = (i) => `2026-12-${String(i + 1).padStart(2, '0')}`;
const LABELS = (i) => `Dec ${i + 1}`;
const week = [3, 0, 5, 2, 8, 1, 4].map((value, i) => ({day: day(i), label: LABELS(i), value, display: String(value)}));
const quarter = Array.from({length: 90}, (_, i) => ({
  day: 'd' + i,
  label: 'Day ' + (i + 1),
  value: (i * 37) % 11,
  display: '$' + ((i * 37) % 11).toFixed(2),
}));
const families = [
  {label: 'opus-5-5', value: 41.2, display: '$41.20', hint: '1.2M in · 3.4M out · 88.0M cache read · 2.1M cache write'},
  {
    label: 'sonnet-5',
    value: 6.05,
    display: '$6.05',
    hint: '300.0k in · 410.0k out · 9.0M cache read · 120.0k cache write',
  },
  {label: 'haiku-4-5', value: 0.4, display: '$0.40'},
  {
    label: 'meta-llama/llama-3.3-70b-instruct-with-a-very-long-variant-name:free',
    value: 0,
    display: 'unknown',
    hint: '40.0k in · 3.1k out · 0 cache read · 0 cache write',
  },
  {label: 'qwen3:32b', value: 0, display: '–'},
];

export const stat = {
  name: 'Stat',
  note: 'Headline numbers in a StatGroup that wraps to the width',
  states: {
    default: () => html`
      <${StatGroup} label="Last 7 days">
        <${Stat} label="Sessions ended" value="14" hint="worker 12 · pm 2" />
        <${Stat} label="Estimated cost" value="$47.65" hint="worker $30.10 · pm $17.55" />
        <${Stat} label="PRs merged" value="9" />
        <${Stat} label="Cost per merged PR" value="$5.29" />
        <${Stat} label="Lifetime" value="1h30m" hint="median · p90 40h48m" />
      <//>
    `,
    'no data': () => html`
      <${StatGroup} label="Last 7 days">
        <${Stat} label="Cost per merged PR" value="–" />
        <${Stat} label="Lifetime" value="–" hint="median · p90 –" />
      <//>
    `,
    'hostile text': () => html`
      <${StatGroup} label=${HOSTILE}><${Stat} label=${HOSTILE} value=${HOSTILE} hint=${HOSTILE} /><//>
    `,
  },
};

export const bars = {
  name: 'BarList and DayBars',
  note: 'One-series bars; values always in text, and a table for screen readers',
  states: {
    'bar list': () => html`
      <${BarList} label="Cost by model" rows=${families} />
    `,
    'fixed max': () => html`
      <${BarList}
        label="Per 100 sessions"
        max=${100}
        rows=${[
          {label: 'Tool failures', value: 150, display: '150.0 (6)', hint: 'A tool call failed'},
          {label: 'Stuck', value: 25, display: '25.0 (1)'},
          {label: 'Stalled', value: 0, display: '0.0 (0)'},
        ]}
      />
    `,
    'bar list empty': () => html`
      <${BarList} label="Cost by model" rows=${[]} empty="No spend in this range." />
    `,
    'days, a week': () => html`
      <${DayBars} label="Sessions per day" days=${week} />
    `,
    'days, 90': () => html`
      <${DayBars} label="Cost per day" days=${quarter} />
    `,
    'days, all zero': () => html`
      <${DayBars} label="PRs merged per day" days=${week.map((d) => ({...d, value: 0, display: '0'}))} />
    `,
    'hostile text': () => html`
      <div class="cat-col">
        <${BarList} label=${HOSTILE} rows=${[{label: HOSTILE, value: 1, display: HOSTILE, hint: HOSTILE}]} />
        <${DayBars} label=${HOSTILE} unit=${HOSTILE} days=${[{day: 'x', label: HOSTILE, value: 1, display: HOSTILE}]} />
      </div>
    `,
  },
};
