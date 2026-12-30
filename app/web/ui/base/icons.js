// The icon set: Lucide paths (ISC) on a 24px grid with a 2px stroke. A string is a path,
// ['c', cx, cy, r] is a circle. Icons are decorative (aria-hidden); the control carries the label.
import {html} from './html.js';

export const ICONS = {
  check: ['M20 6 9 17l-5-5'],
  cpu: [
    'M12 20v2',
    'M12 2v2',
    'M17 20v2',
    'M17 2v2',
    'M2 12h2',
    'M2 17h2',
    'M2 7h2',
    'M20 12h2',
    'M20 17h2',
    'M20 7h2',
    'M7 20v2',
    'M7 2v2',
    'M4 4h16v16H4z',
    'M8 8h8v8H8z',
  ],
  x: ['M18 6 6 18', 'M6 6l12 12'],
  chev: ['m6 9 6 6 6-6'],
  up: ['m18 15-6-6-6 6'],
  right: ['m9 18 6-6-6-6'],
  left: ['m15 18-6-6 6-6'],
  panelClose: ['M3 3h18v18H3z', 'M9 3v18', 'm16 15-3-3 3-3'],
  panelOpen: ['M3 3h18v18H3z', 'M9 3v18', 'm14 9 3 3-3 3'],
  copy: ['M8 8h12v12H8z', 'M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3'],
  refresh: ['M21 12a9 9 0 1 1-2.64-6.36L21 8', 'M21 3v5h-5'],
  flag: ['M5 22V4', 'M5 4h12l-2.5 4L17 12H5'],
  terminal: ['m4 17 6-6-6-6', 'M12 19h8'],
  message: ['M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z'],
  sliders: ['M4 21v-7', 'M4 10V3', 'M12 21v-9', 'M12 8V3', 'M20 21v-5', 'M20 12V3', 'M1 14h6', 'M9 8h6', 'M17 16h6'],
  list: ['M8 6h13', 'M8 12h13', 'M8 18h13', 'M3.5 6h.01', 'M3.5 12h.01', 'M3.5 18h.01'],
  pr: [['c', 18, 18, 3], ['c', 6, 6, 3], 'M13 6h3a2 2 0 0 1 2 2v7', 'M6 9v12'],
  prdraft: [['c', 18, 18, 3], ['c', 6, 6, 3], 'M18 6V5', 'M18 11v-1', 'M6 9v12'],
  merged: [['c', 18, 18, 3], ['c', 6, 6, 3], 'M6 21V9a9 9 0 0 0 9 9'],
  prclosed: [['c', 6, 6, 3], ['c', 18, 18, 3], 'M6 9v12', 'm21 3-5 5', 'm16 3 5 5', 'M18 11.5V15'],
  issue: [
    ['c', 12, 12, 9],
    ['c', 12, 12, 1.5],
  ],
  jira: ['M12 2.5 21.5 12 12 21.5 2.5 12z', 'M12 8.5 15.5 12 12 15.5 8.5 12z'],
  upload: ['M12 15V3', 'm7 8 5-5 5 5', 'M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4'],
  ext: ['M15 3h6v6', 'M10 14 21 3', 'M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6'],
  wrench: [
    'M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94z',
  ],
  split: ['M16 3h5v5', 'M8 3H3v5', 'M12 22v-8.3a4 4 0 0 0-1.17-2.87L3 3', 'm15 9 6-6'],
  handoff: ['m16 3 4 4-4 4', 'M20 7H4', 'm8 21-4-4 4-4', 'M4 17h16'],
  alert: [['c', 12, 12, 9], 'M12 8v4', 'M12 16h.01'],
  pulse: ['M22 12h-4l-3 9L9 3l-3 9H2'],
  help: [['c', 12, 12, 9], 'M9.1 9a3 3 0 0 1 5.8 1c0 2-3 3-3 3', 'M12 17h.01'],
  plus: ['M12 5v14', 'M5 12h14'],
  minus: ['M5 12h14'],
  graph: ['M3 3h8v8H3z', 'M13 13h8v8h-8z', 'M7 11v4a2 2 0 0 0 2 2h4'],
  user: [['c', 12, 8, 4], 'M4 21a8 8 0 0 1 16 0'],
  bot: ['M4 8h16v12H4z', 'M12 8V4', 'M9 13v2', 'M15 13v2'],
  trash: ['M3 6h18', 'M8 6V4h8v2', 'm6 6 1 14h10l1-14'],
  clock: [['c', 12, 12, 9], 'M12 7v5l3 2'],
  globe: [['c', 12, 12, 9], 'M3 12h18', 'M12 3a14 14 0 0 1 0 18a14 14 0 0 1 0-18'],
  plug: ['M12 22v-5', 'M9 8V2', 'M15 8V2', 'M18 8v5a6 6 0 0 1-12 0V8z'],
  send: ['M22 2 11 13', 'm22 2-7 20-4-9-9-4z'],
  circle: [['c', 12, 12, 8]],
  palette: [
    ['c', 12, 12, 9],
    ['c', 8, 10, 1],
    ['c', 12, 7.5, 1],
    ['c', 16, 10, 1],
  ],
  splitRight: ['M3 3h18v18H3z', 'M12 3v18'],
  splitDown: ['M3 3h18v18H3z', 'M3 12h18'],
  zoom: ['M15 3h6v6', 'M9 21H3v-6', 'M21 3l-7 7', 'M3 21l7-7'],
  unzoom: ['M4 14h6v6', 'M20 10h-6V4', 'M14 10l7-7', 'M3 21l7-7'],
  dots: [
    ['c', 5, 12, 1],
    ['c', 12, 12, 1],
    ['c', 19, 12, 1],
  ],
  search: [['c', 11, 11, 7], 'm21 21-4.3-4.3'],
  branch: ['M6 3v12', ['c', 18, 6, 3], ['c', 6, 18, 3], 'M18 9a9 9 0 0 1-9 9'],
  board: ['M6 5v11', 'M12 5v6', 'M18 5v14'],
  chart: ['M3 3v18h18', 'M8 17v-5', 'M13 17V8', 'M18 17v-3'],
};

export function Icon({n, size, style}) {
  return html`
    <svg
      class="dx-icon"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      stroke-width="2"
      stroke-linecap="round"
      stroke-linejoin="round"
      aria-hidden="true"
      style=${size ? {width: size, height: size, ...style} : style}
    >
      ${(ICONS[n] || []).map((s) =>
        typeof s === 'string'
          ? html`
              <path d=${s} />
            `
          : html`
              <circle cx=${s[1]} cy=${s[2]} r=${s[3]} />
            `,
      )}
    </svg>
  `;
}
