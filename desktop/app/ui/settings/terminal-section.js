// The Terminal section: the fields that the old settings dialog held. Every change reaches all open
// terminals at once through the settings store.
import {html, useEffect, useState, Field, Input, Switch} from 'devbox/ui';
import {FONT_SIZES, parseFontSize} from '../terminal/settings-model.js';
import {settings} from '../terminal/settings.js';
import {unreadableNotes} from './problems.js';

function Notes({notes}) {
  return notes.map(
    (note) => html`
      <p class="dx-note err" role="status" key=${note.id}>${note.text}</p>
    `,
  );
}

export function TerminalSection() {
  const initial = settings.get();
  const [values, setValues] = useState(initial);
  const [sizeText, setSizeText] = useState(String(initial.fontSize));
  const [problems, setProblems] = useState(settings.problems());
  const [loadFailure, setLoadFailure] = useState(settings.failure());
  const [failed, setFailed] = useState(null);
  useEffect(() => {
    const stop = settings.onChange(() => {
      const next = settings.get();
      setValues(next);
      setSizeText((text) => (parseFontSize(text) === next.fontSize ? text : String(next.fontSize)));
      setProblems(settings.problems());
      setLoadFailure(settings.failure());
    });
    settings.load();
    return stop;
  }, []);
  const change = (part) => {
    setFailed(null);
    settings.change(part, setFailed);
  };
  const changeSize = (text) => {
    setSizeText(text);
    const fontSize = parseFontSize(text);
    if (fontSize !== null) change({fontSize});
  };
  const sizeError = parseFontSize(sizeText) === null && `A whole number from ${FONT_SIZES.min} to ${FONT_SIZES.max}.`;
  return html`
    <${Notes} notes=${unreadableNotes(problems)} />
    ${
      loadFailure &&
      html`
        <p class="dx-note err" role="alert">The settings couldn’t be read: ${String(loadFailure)}</p>
      `
    }
    <${Field} id="terminal-font" label="Font" hint="A font of this computer. Leave it empty for the app’s own.">
      <${Input}
        id="terminal-font"
        value=${values.fontFamily}
        placeholder="JetBrains Mono"
        onInput=${(fontFamily) => change({fontFamily})}
      />
    <//>
    <${Field} id="terminal-font-size" label="Font size" error=${sizeError}>
      <${Input}
        id="terminal-font-size"
        type="number"
        min=${FONT_SIZES.min}
        max=${FONT_SIZES.max}
        value=${sizeText}
        onInput=${changeSize}
      />
    <//>
    <${Field}
      id="terminal-option"
      label="Option as Meta"
      hint="On macOS, Option sends Meta instead of typing special characters."
    >
      <${Switch}
        id="terminal-option"
        checked=${values.optionAsMeta}
        onChange=${(optionAsMeta) => change({optionAsMeta})}
      />
    <//>
    ${
      failed &&
      html`
        <p class="dx-note err" role="alert">Not saved: ${String(failed)}</p>
      `
    }
  `;
}
