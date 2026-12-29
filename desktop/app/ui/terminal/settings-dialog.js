// The dialog behind the button in a terminal's header.
import {html, Button, Field, Input, Modal, Overlay, Switch, openOverlay, useState} from 'devbox/ui';
import {FONT_SIZES, parseFontSize} from './settings-model.js';
import {settings} from './settings.js';

export function SettingsDialog({onClose}) {
  const [values, setValues] = useState(settings.get());
  const [sizeText, setSizeText] = useState(String(values.fontSize));
  const [failed, setFailed] = useState(null);
  const change = (part) => {
    setValues({...values, ...part});
    settings.change(part, setFailed);
  };
  const changeSize = (text) => {
    setSizeText(text);
    const fontSize = parseFontSize(text);
    if (fontSize !== null) change({fontSize});
  };
  const sizeError = parseFontSize(sizeText) === null && `A whole number from ${FONT_SIZES.min} to ${FONT_SIZES.max}.`;
  const footer = html`
    <${Button} variant="primary" onClick=${onClose}>Done<//>
  `;
  return html`
    <${Modal} title="Terminal settings" sub="For every terminal of this app." footer=${footer} onClose=${onClose}>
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
          <p role="alert">Not saved: ${String(failed)}</p>
        `
      }
    <//>
  `;
}

export function openSettings() {
  openOverlay(
    (close) => html`
      <${Overlay} onClose=${close}>
        <${SettingsDialog} onClose=${close} />
      <//>
    `,
  );
}
