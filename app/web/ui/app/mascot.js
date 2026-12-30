// The devbox mark, a developer in a box, on a 16x16 pixel grid. Favicons don't animate, so a moving
// pose is redrawn by its page, one FRAME at a time. No DOM and no imports: the attention worker loads it.

const GREENS = {base: '#16A34A', light: '#22C55E'};
const HEX = /^#[0-9a-f]{6}$/i;
const OUTLINE = '#18181B';
const CURSOR = '#4ADE80';
const CURSOR_WAITING = '#f59e0b';
const MOUTH = '#C48B6B';

export const MOVING_POSES = new Set(['working', 'waiting']);

const rect = (x, y, width, height, fill) =>
  `<rect x="${x}" y="${y}" width="${width}" height="${height}" fill="${fill}"/>`;

const lighten = (hex) =>
  '#' +
  [1, 3, 5]
    .map((i) => {
      const v = parseInt(hex.slice(i, i + 2), 16);
      return Math.round(v + (255 - v) / 4)
        .toString(16)
        .padStart(2, '0');
    })
    .join('');

const hoodieColors = (hoodie) => (HEX.test(hoodie || '') ? {base: hoodie, light: lighten(hoodie)} : GREENS);

function eyes(pose) {
  if (pose && !['working', 'waiting', 'done'].includes(pose)) return rect(6, 4, 1, 1, MOUTH) + rect(9, 4, 1, 1, MOUTH);
  const y = pose === 'waiting' ? 3 : 4;
  return rect(6, y, 1, 1, '#1E1E24') + rect(9, y, 1, 1, '#1E1E24') + rect(7, y, 2, 1, '#888899');
}

const mouth = (pose) =>
  rect(7, 6, 2, 1, MOUTH) + (pose === 'done' ? rect(6, 5, 1, 1, MOUTH) + rect(9, 5, 1, 1, MOUTH) : '');

function developer(pose, hoodie) {
  const {base, light} = hoodieColors(hoodie);
  return (
    // headphones band, hair, face
    rect(6, 0, 4, 1, '#3F3F46') +
    rect(5, 1, 1, 1, '#3F3F46') +
    rect(10, 1, 1, 1, '#3F3F46') +
    rect(6, 1, 4, 1, '#2A1D18') +
    rect(5, 2, 6, 1, '#2A1D18') +
    rect(5, 3, 6, 4, '#F2C6A0') +
    eyes(pose) +
    mouth(pose) +
    // earcups, hoodie, outline
    rect(4, 3, 1, 3, '#EF4444') +
    rect(11, 3, 1, 3, '#EF4444') +
    rect(4, 7, 8, 2, base) +
    rect(5, 7, 6, 1, light) +
    `<path fill="${OUTLINE}" d="M5 0h1v1h-1zM10 0h1v1h-1zM4 1h1v2h-1zM11 1h1v2h-1zM3 3h1v3h-1zM12 3h1v3h-1z` +
    'M4 6h1v1h-1zM11 6h1v1h-1z"/>'
  );
}

function box() {
  return (
    // flaps, body, shading, rim, the ">" prompt, outline
    rect(2, 7, 2, 1, '#D49B6A') +
    rect(1, 8, 2, 1, '#D49B6A') +
    rect(12, 7, 2, 1, '#D49B6A') +
    rect(13, 8, 2, 1, '#D49B6A') +
    rect(3, 9, 10, 6, '#C1834E') +
    rect(10, 9, 3, 6, '#9E6536') +
    rect(3, 9, 10, 1, '#E0AC7B') +
    rect(4, 11, 1, 1, CURSOR) +
    rect(5, 12, 1, 1, CURSOR) +
    rect(4, 13, 1, 1, CURSOR) +
    `<path fill="${OUTLINE}" d="M2 6h2v1h-2zM12 6h2v1h-2zM1 7h1v1h-1zM14 7h1v1h-1zM0 8h1v1h-1zM15 8h1v1h-1z` +
    'M1 9h2v1h-2zM13 9h2v1h-2zM2 9h1v6h-1zM13 9h1v6h-1zM3 15h10v1h-10z"/>'
  );
}

// The "_" after the prompt: it blinks while the pose moves, and is gone while idle.
function cursor(pose, frame) {
  if (pose && !MOVING_POSES.has(pose) && pose !== 'done') return '';
  if (MOVING_POSES.has(pose) && frame % 2) return '';
  return rect(7, 13, 2, 1, pose === 'waiting' ? CURSOR_WAITING : CURSOR);
}

/**
 * The shapes of the mark. No POSE is the plain drawing; 'working', 'waiting' and 'done' are agent
 * states, and any other pose is asleep. HOODIE is a #rrggbb that replaces the green.
 */
export function mascotArt({hoodie, pose, frame = 0} = {}) {
  const bob = pose === 'working' && frame % 2;
  const person = developer(pose, hoodie);
  return (
    rect(4, 6, 8, 3, '#4A2E1B') +
    (bob ? `<g transform="translate(0 1)">${person}</g>` : person) +
    box() +
    cursor(pose, frame)
  );
}

/** The plain mark, or a posed one, as a whole SVG document. */
export const mascotSvg = (options) =>
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" shape-rendering="crispEdges">' +
  mascotArt(options) +
  '</svg>';
