// The General section: what the app opens on at launch.
import {html, useEffect, useState, Button, Field, Select} from 'devbox/ui';
import {startup} from './startup.js';
import {unreadableNotes} from './problems.js';

const OPTIONS = [
  {value: 'overview', label: 'Overview'},
  {value: 'last-session', label: 'The last session'},
];

function Notes({notes}) {
  return notes.map(
    (note) => html`
      <p class="dx-note err" role="status" key=${note.id}>${note.text}</p>
    `,
  );
}

export function GeneralSection() {
  const [values, setValues] = useState(startup.get());
  const [problems, setProblems] = useState(startup.problems());
  const [loadFailure, setLoadFailure] = useState(startup.failure());
  const [failed, setFailed] = useState(null);
  useEffect(() => {
    const stop = startup.onChange(() => {
      setValues(startup.get());
      setProblems(startup.problems());
      setLoadFailure(startup.failure());
    });
    startup.load();
    return stop;
  }, []);
  const change = (openOn) => {
    setFailed(null);
    startup.change({openOn}, setFailed);
  };
  const retry = () => change(values.openOn);
  return html`
    <${Notes} notes=${unreadableNotes(problems)} />
    ${
      loadFailure &&
      html`
        <p class="dx-note err" role="alert">The setting couldn’t be read: ${String(loadFailure)}</p>
      `
    }
    <${Field} id="general-open-on" label="Open the app on" hint="The app opens here when it starts.">
      <${Select} id="general-open-on" value=${values.openOn} options=${OPTIONS} onChange=${change} />
    <//>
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
