// /dev/components: every component in each of its fixture states, with switches for theme,
// density and width. Plugin overrides show beside the default they replace.
import {html, render, useState, Seg, Select, TopBar, Badge, registry} from 'devbox/ui';
import {appearance, resolved, setAppearance} from '../../ui/theme/boot.js';
import {THEMES as MANIFEST, DEFAULT} from '../../ui/theme/theme-model.js';
import {FIXTURES} from '../../ui/fixtures/index.js';

// Graphite following the system, then every theme in each mode it declares (the default theme's are
// Light and Dark, a two-mode theme's are its label and "<label> dark"), custom ones included.
const modeLabel = (t, mode) =>
  t.id === DEFAULT.theme
    ? mode[0].toUpperCase() + mode.slice(1)
    : t.modes.length === 2 && mode === 'dark'
      ? `${t.label} dark`
      : t.label;
const THEMES = {
  System: `${DEFAULT.theme}/system`,
  ...Object.fromEntries(MANIFEST.flatMap((t) => t.modes.map((m) => [modeLabel(t, m), `${t.id}/${m}`]))),
};
const WIDTHS = {'Phone 380': '380px', 'Sidebar 340': '340px', 'Desktop 1040': '1040px'};
const DENSITIES = ['Compact', 'Comfortable'];

const keyOf = (map, value) => Object.keys(map).find((k) => map[k] === value);

function State({name, fn}) {
  let body;
  try {
    body = fn();
  } catch (e) {
    body = html`
      <span class="cat-err">${e.message}</span>
    `;
  }
  return html`
    <div class="cat-state">
      <small>${name}</small>
      <div class="cat-frame">${body}</div>
    </div>
  `;
}

function Group({id, fixture}) {
  return html`
    <section class="cat-group" id=${id}>
      <header>
        <h2>${fixture.name}</h2>
        <p>${fixture.note}</p>
      </header>
      <div class="cat-states">
        ${Object.entries(fixture.states).map(
          ([name, fn]) => html`
            <${State} key=${name} name=${name} fn=${fn} />
          `,
        )}
      </div>
    </section>
  `;
}

// Each installed override next to its default with the same fixture, plus refused or failed ones.
function Overrides() {
  const names = Object.keys(registry.contracts).filter((n) => registry.overrideOf(n));
  const errors = registry.errors();
  if (!names.length && !errors.length) return null;
  const fixture = FIXTURES.registry.states;
  return html`
    <section class="cat-group">
      <header>
        <h2>Overrides</h2>
        <p>Plugin overrides beside the default, with the same fixture.</p>
      </header>
      <div class="cat-states">
        ${names.map(
          (n) => html`
            <${State}
              name=${n + ' · default'}
              fn=${() => {
                const D = registry.defaultOf(n);
                return html`
                  <${D} ...${fixture[n]().props} />
                `;
              }}
            />
            <${State} name=${n + ' · override'} fn=${fixture[n]} />
          `,
        )}
      </div>
      ${errors.map(
        (e) => html`
          <p class="cat-err">${e.name} (${e.source}): ${e.message}</p>
        `,
      )}
    </section>
  `;
}

function Catalog() {
  // A stored pair with no entry of its own (Grove following the system) shows as the pair in effect.
  const [th, setTh] = useState(
    () =>
      keyOf(THEMES, appearance().theme + '/' + appearance().mode) ||
      keyOf(THEMES, resolved().theme + '/' + resolved().mode) ||
      'System',
  );
  const [density, setDensity] = useState(
    document.documentElement.dataset.density === 'comfortable' ? 'Comfortable' : 'Compact',
  );
  const [width, setWidth] = useState('Sidebar 340');
  const pickTheme = (k) => {
    setTh(k);
    const [theme, mode] = THEMES[k].split('/');
    setAppearance({theme, mode});
  };
  return html`
    <${TopBar}
      crumb=${html`
        <b>Components</b>
        <${Badge}>${Object.keys(FIXTURES).length}<//>
      `}
    />
    <div class="cat-controls">
      <label>
        Theme${' '}
        <${Select} label="Theme" value=${th} options=${Object.keys(THEMES)} onChange=${pickTheme} />
      </label>
      <label>
        Size${' '}
        <${Seg} size="sm" label="Size" options=${DENSITIES} value=${density} onChange=${setDensity} />
      </label>
      <label>
        Width${' '}
        <${Seg} size="sm" label="Width" options=${Object.keys(WIDTHS)} value=${width} onChange=${setWidth} />
      </label>
    </div>
    <main class="cat-main dx" data-density=${density.toLowerCase()} style=${{'--cat-w': WIDTHS[width]}}>
      ${Object.entries(FIXTURES).map(
        ([id, f]) => html`
          <${Group} key=${id} id=${id} fixture=${f} />
        `,
      )}
      <${Overrides} />
    </main>
  `;
}

render(
  html`
    <${Catalog} />
  `,
  document.getElementById('catalog'),
);
