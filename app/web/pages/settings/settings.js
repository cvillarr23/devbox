// The Settings page: categories on the left, the picked one's cards on the right. Settings come from
// GET /api/settings, and settings-categories.js places each one on a card, so a section added to the
// registry on the server appears here without a page change. Text from the server goes through htm,
// which escapes it.
import {
  html,
  render,
  useState,
  useEffect,
  useRef,
  useMemo,
  Section,
  Field,
  Select,
  Switch,
  Seg,
  Button,
  TopBar,
  Empty,
  Loading,
  SettingsShell,
  CategoryNav,
} from 'devbox/ui';
import {appearance, resolved, setAppearance, setDensity, density} from '../../ui/theme/boot.js';
import {THEMES, canFollow, themeText, themeHint, modeHint, followHint} from '../../ui/theme/theme-model.js';
import {api} from './settings-api.js';
import {mountChrome} from '../../ui/app/attention-feed.js';
import {
  UpdatesSection,
  SecuritySection,
  AboutSection,
  TelemetrySection,
  CollectorSection,
} from './settings-sections.js';
import {PairingSection} from './settings-pairing-section.js';
import {DotfilesSection} from './settings-dotfiles-section.js';
import {Fields, FieldsCard} from './settings-fields.js';
import {ServicesPane, WidgetsSection, RestartBanner, RestartCard} from './settings-panes.js';
import {SessionLayoutsSection} from './settings-session-layouts-card.js';

const {DEFAULT, layout, parseHash, hashFor, search, hitCount} = window.devboxSettingsCategories;
const THEME_OPTIONS = THEMES.map((t) => ({value: t.id, label: themeText(t)}));
const MODE_LABELS = {light: 'Light', dark: 'Dark'};
const DENSITY_LABELS = {auto: 'Auto', compact: 'Compact', comfortable: 'Comfortable'};

// Re-renders when boot.js changes the root's theme or mode, as it does when the OS switches; returns a
// function that re-renders after a choice that leaves both attributes as they were.
function useRootTheme() {
  const [, setTick] = useState(0);
  useEffect(() => {
    const observer = new MutationObserver(() => setTick((t) => t + 1));
    observer.observe(document.documentElement, {attributes: true, attributeFilter: ['data-theme', 'data-mode']});
    return () => observer.disconnect();
  }, []);
  return () => setTick((t) => t + 1);
}

// Theme, mode and density apply live. A choice stays in this browser and wins there; the registry keeps
// the latest one as the gateway default for browsers that have not chosen. The mode stays stored under
// a one-mode theme, so leaving that theme brings back the mode and Follow system the user had.
function AppearanceSection({settings, onSave}) {
  const byKey = Object.fromEntries(settings.map((s) => [s.key, s]));
  const refresh = useRootTheme();
  const [dens, setDens] = useState(density);
  const look = appearance();
  const shown = resolved();
  const fixed = !canFollow(look.theme);
  const commit = (next) => {
    setAppearance(next);
    refresh();
    onSave({'appearance.theme': next.theme, 'appearance.mode': next.mode});
  };
  const pickDensity = (label) => {
    const value = Object.keys(DENSITY_LABELS).find((k) => DENSITY_LABELS[k] === label);
    setDensity(value);
    setDens(value);
    onSave({'appearance.density': value});
  };
  const themeRow = html`
    <${Field} id="appearance-theme" label="Theme" hint=${themeHint(look, shown)}>
      <${Select}
        id="appearance-theme"
        label="Theme"
        value=${look.theme}
        options=${THEME_OPTIONS}
        onChange=${(theme) => commit({...look, theme})}
      />
    <//>
  `;
  const modeRow = html`
    <${Field} id="appearance-mode" label="Mode" hint=${modeHint(look, shown)}>
      <${Seg}
        id="appearance-mode"
        label="Mode"
        options=${Object.values(MODE_LABELS)}
        value=${MODE_LABELS[shown.mode]}
        disabled=${fixed || look.mode === 'system'}
        onChange=${(label) => commit({...look, mode: label.toLowerCase()})}
      />
    <//>
  `;
  const followRow = html`
    <${Field} id="appearance-follow" label="Follow system" hint=${followHint(look)}>
      <${Switch}
        id="appearance-follow"
        label="Follow system"
        checked=${!fixed && look.mode === 'system'}
        disabled=${fixed}
        onChange=${(on) => commit({...look, mode: on ? 'system' : shown.mode})}
      />
    <//>
  `;
  const densityRow = html`
    <${Field} id="appearance-density" label="Density" hint=${byKey['appearance.density']?.description}>
      <${Seg}
        id="appearance-density"
        label="Density"
        options=${Object.values(DENSITY_LABELS)}
        value=${DENSITY_LABELS[dens]}
        onChange=${pickDensity}
      />
    <//>
  `;
  return html`
    <${Section} title="Appearance" heading=${2}>
      <p class="dx-note">
        The choice you make here applies in this browser. Browsers that have not chosen use the gateway default, which
        is the last choice saved here.
      </p>
      ${themeRow}${modeRow}${followRow}${densityRow}
    <//>
  `;
}

// The hash as {category, card}, following Back and Forward. jump(card) names a card in the hash without
// a history entry, so Back still leaves the category rather than stepping through its cards.
function useHashRoute() {
  const [route, setRoute] = useState(() => parseHash(location.hash));
  useEffect(() => {
    const follow = () => setRoute(parseHash(location.hash));
    addEventListener('hashchange', follow);
    return () => removeEventListener('hashchange', follow);
  }, []);
  const jump = (card) => {
    const category = route.category || DEFAULT;
    history.replaceState(null, '', hashFor(category, card));
    setRoute({category, card, at: Date.now()});
  };
  return [route, jump];
}

// Brings the card the route names into view, as each new route lands: a card by its id, a service row
// the same way (ServicesPane opens it), or while filtering the category's matches.
function useScrollTo(route, filtering) {
  useEffect(() => {
    const id = filtering ? 'hits-' + route.category : route.card && 'card-' + route.card;
    const el = id && document.getElementById(id);
    if (el) el.scrollIntoView({block: 'start'});
    else if (!filtering) scrollTo(0, 0);
  }, [route.category, route.card, route.at]);
}

// The Send switch and the pairing: a pair or unpair turns the switch on or off, so it is mounted again to read it.
function TelemetryBlocks() {
  const [paired, setPaired] = useState(0);
  return html`
    <${TelemetrySection} key=${paired} />
    <${PairingSection} onChange=${() => setPaired((n) => n + 1)} />
  `;
}

// The card for each kind settings-categories.js names; 'fields' is a plain card of registry settings.
const CARD_VIEW = {
  fields: (card, ctx) => html`
    <${FieldsCard} card=${card} onSave=${ctx.save} />
  `,
  attention: (card, ctx) => html`
    <${FieldsCard} card=${card} onSave=${ctx.save} />
  `,
  appearance: (card, ctx) => html`
    <${AppearanceSection} settings=${card.settings} onSave=${ctx.saveAll} />
  `,
  layouts: (card, ctx) => html`
    <${SessionLayoutsSection} stored=${ctx.hidden['sessions.layouts']} error=${ctx.error} onSave=${ctx.saveAll} />
  `,
  widgets: (card, ctx) => html`
    <${WidgetsSection} stored=${ctx.hidden['widgets.layout']} onSave=${ctx.saveAll} />
  `,
  telemetry: (card, ctx) => html`
    <${FieldsCard} card=${card} onSave=${ctx.save}>
      <${TelemetryBlocks} />
      <${CollectorSection} />
    <//>
  `,
  security: (card, ctx) => html`
    <${Section} title=${card.title} heading=${2}><${SecuritySection} about=${ctx.about} /><//>
  `,
  updates: (card, ctx) => html`
    <${FieldsCard} card=${card} onSave=${ctx.save}><${UpdatesSection} /><//>
  `,
  dotfiles: (card, ctx) => html`
    <${FieldsCard} card=${card} onSave=${ctx.save}>
      <${DotfilesSection} path=${card.settings.find((s) => s.key === 'dotfiles.path')?.value} />
    <//>
  `,
  about: (card, ctx) => html`
    <${Section} title=${card.title} heading=${2}><${AboutSection} about=${ctx.about} /><//>
  `,
  restart: () => html`
    <${RestartCard} />
  `,
};

function CategoryPane({category, route, ctx}) {
  const cards = category.cards.filter((card) => card.kind !== 'service');
  const services = cards.length < category.cards.length;
  return html`
    ${cards.map(
      (card) => html`
        <div key=${card.id} id=${'card-' + card.id}>${CARD_VIEW[card.kind](card, ctx)}</div>
      `,
    )}
    ${
      services &&
      html`
        <${ServicesPane}
          key=${category.id}
          category=${category}
          about=${ctx.about}
          open=${route.card}
          onSave=${ctx.save}
        />
      `
    }
  `;
}

// A match on a card with its own controls (Appearance, a service, About) links to that card, since
// its fields only make sense there; Appearance's settings do too, as they apply in this browser first.
const linkOnly = (card) =>
  !['fields', 'attention', 'telemetry', 'updates', 'dotfiles'].includes(card.kind) &&
  card.service !== 'fields' &&
  card.service !== 'agent';

// Following a match's link leaves the filter, so the card it names shows.
function CardLink({category, card, onPick}) {
  return html`
    <li><a class="dx-link" href=${hashFor(category.id, card.id)} onClick=${onPick}>${card.title}</a></li>
  `;
}

// Every match for the filter, under its category's name.
function Matches({hits, ctx, onPick}) {
  if (!hits.length)
    return html`
      <${Empty} title="No setting matches that." />
    `;
  return hits.map((hit) => {
    const editable = hit.settings.filter(({card}) => !linkOnly(card)).map(({setting}) => setting);
    const links = [
      ...new Map(
        [...hit.cards, ...hit.settings.filter(({card}) => linkOnly(card)).map(({card}) => card)].map((card) => [
          card.id,
          card,
        ]),
      ).values(),
    ];
    return html`
      <div key=${hit.category.id} id=${'hits-' + hit.category.id}>
        <h2 class="hit-hd">${hit.category.label}</h2>
        ${
          editable.length > 0 &&
          html`
            <${Section} title=${hit.category.label + ' settings'} heading=${3}>
              <${Fields} settings=${editable} onSave=${ctx.save} />
            <//>
          `
        }
        ${
          links.length > 0 &&
          html`
            <ul class="dx-hits">
              ${links.map(
                (card) => html`
                  <${CardLink} key=${card.id} category=${hit.category} card=${card} onPick=${onPick} />
                `,
              )}
            </ul>
          `
        }
      </div>
    `;
  });
}

const hitsByCategory = (hits) => Object.fromEntries(hits.map((hit) => [hit.category.id, hitCount(hit)]));

// Writes go one after another, so quick changes reach the gateway in the order they were made, and only
// the newest answer (load or write) replaces the page's settings, so an older one never lands on top.
function useSettings() {
  const [data, setData] = useState(null); // {sections, hidden}
  const [error, setError] = useState('');
  const [pending, setPending] = useState(() => []);
  const ticket = useRef(0);
  const queue = useRef(Promise.resolve());
  const apply = (mine, result) => {
    if (mine === ticket.current) {
      setData({sections: result.sections, hidden: result.hidden || {}});
      setError('');
    }
  };
  const load = () => {
    const mine = ++ticket.current;
    api('/api/settings').then(
      (r) => apply(mine, r),
      (e) => mine === ticket.current && setError(e.message),
    );
  };
  useEffect(load, []);
  // CHANGES is {key: value}; resolves true once saved. Appearance saves its theme and mode in one write.
  const saveAll = (changes) => {
    const mine = ++ticket.current;
    const write = async () => {
      try {
        const result = await api('/api/settings', 'PATCH', changes);
        setPending((p) => [...new Set([...p, ...(result.restart_required || [])])]);
        apply(mine, result);
        return true;
      } catch (e) {
        setError(Object.keys(changes).join(', ') + ': ' + e.message);
        return false;
      }
    };
    const done = queue.current.then(write);
    queue.current = done;
    return done;
  };
  return {data, error, pending, load, saveAll, save: (key, value) => saveAll({[key]: value})};
}

function App() {
  const settings = useSettings();
  const [about, setAbout] = useState({});
  const [route, jump] = useHashRoute();
  const [filter, setFilter] = useState('');
  useEffect(() => {
    api('/api/settings/about').then(setAbout, () => {});
  }, []);
  const categories = useMemo(() => layout(settings.data ? settings.data.sections : []), [settings.data]);
  const hits = useMemo(() => search(categories, filter), [categories, filter]);
  const filtering = filter.trim() !== '';
  useScrollTo(route, filtering);
  const current = categories.find((c) => c.id === (route.category || DEFAULT));
  const ctx = {
    about,
    hidden: settings.data ? settings.data.hidden : {},
    save: settings.save,
    saveAll: settings.saveAll,
    error: settings.error,
  };
  const nav = html`
    <${CategoryNav}
      categories=${categories}
      current=${route.category || (filtering ? '' : DEFAULT)}
      groups=${current.cards.map((c) => ({id: c.id, title: c.title}))}
      onGroup=${jump}
      filter=${filter}
      onFilter=${setFilter}
      hits=${hitsByCategory(hits)}
    />
  `;
  const header = html`
    <p class="dx-note">
      Gateway-wide settings. Each value shows where it comes from; changes are saved to${' '}
      <code>local.toml</code>
      ${' '}on this machine.
    </p>
    ${
      settings.error &&
      html`
        <div role="alert">
          <${Empty}
            err
            title=${settings.error}
            action=${
              !settings.data &&
              html`
                <${Button} size="sm" onClick=${settings.load}>Retry<//>
              `
            }
          />
        </div>
      `
    }
  `;
  const banner =
    settings.pending.length > 0 &&
    html`
      <${RestartBanner} keys=${settings.pending} />
    `;
  const body = !settings.data
    ? !settings.error &&
      html`
        <${Loading} rows=${5} />
      `
    : filtering
      ? html`
          <${Matches} hits=${hits} ctx=${ctx} onPick=${() => setFilter('')} />
        `
      : html`
          <${CategoryPane} category=${current} route=${route} ctx=${ctx} />
        `;
  return html`
    <${TopBar}
      crumb=${html`
        <b>Settings</b>
      `}
    />
    <${SettingsShell}
      nav=${nav}
      detail=${!!route.category}
      title=${filtering ? `Matches for “${filter.trim()}”` : current.label}
      header=${header}
      banner=${banner}
    >
      ${body}
    <//>
  `;
}

render(
  html`
    <${App} />
  `,
  document.getElementById('app'),
);
mountChrome();
