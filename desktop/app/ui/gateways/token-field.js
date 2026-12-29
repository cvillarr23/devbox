import {html, Field, Input} from 'devbox/ui';
import {keychainHint} from './gateways-model.js';

/** The access token, for the dialogs that take one. */
export function TokenField({value, onInput, error, disabled}) {
  return html`
    <${Field} id="gateway-token" label="Access token" hint=${keychainHint(navigator.userAgent)} error=${error}>
      <${Input}
        id="gateway-token"
        type="password"
        autocomplete="off"
        value=${value}
        onInput=${onInput}
        disabled=${disabled}
      />
    <//>
  `;
}

/** Runs ACTION on submit, so that Enter works in the fields. The buttons name the form by ID. */
export function DialogForm({id, action, children}) {
  const submit = (e) => {
    e.preventDefault();
    action();
  };
  return html`
    <form id=${id} class="gateway-form" onSubmit=${submit}>${children}</form>
  `;
}
