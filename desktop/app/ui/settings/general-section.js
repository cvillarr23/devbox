// The General section: what the app opens on at launch, whether prompts show as cards, whether the widgets panel
// shows, whose links open, and Quit.
import {html, useEffect, useState, Button, Field, Select, Switch} from 'devbox/ui';
import {linkSettings} from '../links/settings.js';
import {promptSettings} from '../prompts/settings.js';
import {panelSettings} from '../widgets/settings.js';
import {startup} from './startup.js';
import {unreadableNotes} from './problems.js';
import {core as app} from './app-core.js';

const OPTIONS = [
  {value: 'overview', label: 'Overview'},
  {value: 'last-session', label: 'The last layout'},
];

const CLAIM_FOR = [
  {value: 'panes', label: 'Sessions in a pane'},
  {value: 'all', label: 'All sessions'},
  {value: 'none', label: 'No sessions'},
];

/** STORE's {values, problems, loadFailure}, with {failed, change, retry} for saving. */
function useStore(store) {
  const read = () => ({values: store.get(), problems: store.problems(), loadFailure: store.failure()});
  const [state, setState] = useState(read);
  const [failed, setFailed] = useState(null);
  useEffect(() => {
    const stop = store.onChange(() => setState(read()));
    setState(read());
    store.load();
    return stop;
  }, []);
  const change = (part) => {
    setFailed(null);
    store.change(part, setFailed);
  };
  return {...state, failed, change, retry: () => change(state.values)};
}

/** The settings are in one file. Saving any makes it readable, so all must still say that it isn't. */
function notesOf(stores) {
  const problems = stores.map((store) => store.problems);
  return unreadableNotes({
    file: problems.every((problem) => problem.file),
    keys: problems.flatMap((problem) => problem.keys),
  });
}

function Notes({notes}) {
  return notes.map(
    (note) => html`
      <p class="dx-note err" role="status" key=${note.id}>${note.text}</p>
    `,
  );
}

function StoreErrors({loadFailure, failed, retry}) {
  return html`
    ${
      loadFailure &&
      html`
        <p class="dx-note err" role="alert">The setting couldn’t be read: ${String(loadFailure)}</p>
      `
    }
    ${
      failed &&
      html`
        <div class="dx-note err" role="alert">
          <span>Not saved: ${String(failed)}</span>
          <${Button} size="sm" onClick=${retry}>Try again<//>
        </div>
      `
    }
  `;
}

/** Where there is no menu bar item, as on GNOME, this is the way to end the app. */
function Quit() {
  const [failed, setFailed] = useState(null);
  const quit = () => {
    setFailed(null);
    app.quit().catch(setFailed);
  };
  return html`
    <${Field}
      id="general-quit"
      label="Quit"
      hint="Closing the window keeps the app running. Quitting stops notifications and closes every connection; sessions go on."
    >
      <${Button} id="general-quit" onClick=${quit}>Quit Devbox Desktop<//>
    <//>
    ${
      failed &&
      html`
        <p class="dx-note err" role="alert">The app didn’t quit: ${String(failed)}</p>
      `
    }
  `;
}

export function GeneralSection() {
  const start = useStore(startup);
  const cards = useStore(promptSettings);
  const links = useStore(linkSettings);
  const panel = useStore(panelSettings);
  return html`
    <${Notes} notes=${notesOf([start, cards, panel, links])} />
    <${Field} id="general-open-on" label="Open the app on" hint="The app opens here when it starts.">
      <${Select}
        id="general-open-on"
        value=${start.values.openOn}
        options=${OPTIONS}
        onChange=${(openOn) => start.change({openOn})}
      />
    <//>
    <${StoreErrors} ...${start} />
    <${Field}
      id="general-prompt-cards"
      label="Answer prompts on cards"
      hint="A session that asks something shows a card above its terminal. Without it you answer in the terminal."
    >
      <${Switch}
        id="general-prompt-cards"
        checked=${cards.values.showCards}
        onChange=${(showCards) => cards.change({showCards})}
      />
    <//>
    <${StoreErrors} ...${cards} />
    <${Field}
      id="general-widgets"
      label="Show the widgets panel"
      hint="The widgets of the session in the pane with the keyboard, on the right."
    >
      <${Switch} id="general-widgets" checked=${panel.values.show} onChange=${(show) => panel.change({show})} />
    <//>
    <${StoreErrors} ...${panel} />
    <${Field}
      id="general-links"
      label="Open links from agents"
      hint="A link that an agent opens for you goes to your browser, for these sessions. The dashboard can still open the others."
    >
      <${Select}
        id="general-links"
        value=${links.values.claimFor}
        options=${CLAIM_FOR}
        onChange=${(claimFor) => links.change({claimFor})}
      />
    <//>
    <${StoreErrors} ...${links} />
    <${Quit} />
  `;
}
