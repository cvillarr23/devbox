// The app's window: an empty sidebar and main area, built from the dashboard's components. The page
// never calls a gateway; see desktop/README.md.
import {html, render, useState, Empty, Splitter} from 'devbox/ui';

const SIDEBAR = {min: 200, initial: 290, max: 480};
const STEP = {ArrowLeft: -16, ArrowRight: 16};

const clamp = (width) => Math.min(SIDEBAR.max, Math.max(SIDEBAR.min, width));

/** The width a key asks for, or null when the key is not the splitter's. */
function widthForKey(key, width) {
  if (key === 'Home') return SIDEBAR.min;
  if (key === 'End') return SIDEBAR.max;
  return key in STEP ? clamp(width + STEP[key]) : null;
}

function Window() {
  const [width, setWidth] = useState(SIDEBAR.initial);
  const onKey = (key) => {
    const next = widthForKey(key, width);
    if (next !== null) setWidth(next);
    return next !== null;
  };
  return html`
    <div class="dx-panes app-window" style=${{'--rail-w': `${width}px`}}>
      <nav id="sidebar" class="dx-pane-rail" aria-label="Sessions">
        <${Empty} title="No sessions yet." />
      </nav>
      <${Splitter}
        label="Resize sidebar"
        controls="sidebar"
        value=${width}
        min=${SIDEBAR.min}
        max=${SIDEBAR.max}
        onDrag=${(x) => setWidth(clamp(x))}
        onKey=${onKey}
        onReset=${() => setWidth(SIDEBAR.initial)}
      />
      <main class="dx-pane-main">
        <${Empty} big title="Devbox Desktop" hint="Connecting to a gateway is not built yet." />
      </main>
    </div>
  `;
}

render(
  html`
    <${Window} />
  `,
  document.body,
);
