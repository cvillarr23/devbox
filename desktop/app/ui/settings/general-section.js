// The General section: what the app opens on at launch, and whether prompts show as cards.
import {html, useEffect, useState, Button, Field, Select, Switch} from 'devbox/ui';
import {promptSettings} from '../prompts/settings.js';
import {startup} from './startup.js';
import {unreadableNotes} from './problems.js';

const OPTIONS = [
  {value: 'overview', label: 'Overview'},
  {value: 'last-session', label: 'The last layout'},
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

/** Both settings are in one file. Saving either makes it readable, so both must still say that it isn't. */
function notesOf(one, other) {
  const file = one.problems.file && other.problems.file;
  return unreadableNotes({file, keys: [...one.problems.keys, ...other.problems.keys]});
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

export function GeneralSection() {
  const start = useStore(startup);
  const cards = useStore(promptSettings);
  return html`
    <${Notes} notes=${notesOf(start, cards)} />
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
  `;
}
