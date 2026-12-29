// The dialog that adds a gateway: it looks at the address first, then offers what that gateway accepts.
import {html, useRef, useState, Button, Field, Input, Modal, Overlay} from 'devbox/ui';
import {ACCESS, INSECURE, PROXY, problemText} from './gateways-model.js';
import {DialogForm, TokenField} from './token-field.js';

const FORM = 'add-gateway';

/** The part under the address: what this gateway accepts. */
function SignInChoice({found, token, onToken, problem, busy}) {
  if (found.signIn === 'access')
    return html`
      <p class="dx-note">${ACCESS}</p>
    `;
  if (found.signIn === 'proxy')
    return html`
      <p class="dx-note">${PROXY}</p>
      ${
        problem &&
        html`
          <p class="dx-note err" role="alert">${problem}</p>
        `
      }
    `;
  return html`
    ${
      found.insecure &&
      html`
        <p class="dx-note err">${INSECURE}</p>
      `
    }
    <${TokenField} value=${token} onInput=${onToken} error=${problem} disabled=${busy} />
  `;
}

/** The dialog's look for a step. FOUND is null until the address was checked. */
export function AddGatewayView({
  address,
  label,
  token,
  found,
  problem,
  busy,
  onAddress,
  onLabel,
  onToken,
  onSubmit,
  onClose,
}) {
  const canAdd = found && found.signIn !== 'access';
  const ready = found ? canAdd && (found.signIn === 'proxy' || token.trim()) : address.trim();
  const footer = html`
    <${Button} variant="ghost" onClick=${onClose}>Cancel<//>
    <${Button} variant="primary" type="submit" form=${FORM} loading=${busy} disabled=${!ready}>
      ${found ? 'Add gateway' : 'Check'}
    <//>
  `;
  return html`
    <${Modal} title="Add gateway" onClose=${onClose} footer=${footer}>
      <${DialogForm} id=${FORM} action=${() => ready && !busy && onSubmit()}>
        <${Field}
          id="gateway-address"
          label="Address"
          hint="Where you open the dashboard, such as https://devbox.example.com"
          error=${found ? '' : problem}
        >
          <${Input}
            id="gateway-address"
            value=${address}
            onInput=${onAddress}
            autocapitalize="off"
            spellcheck="false"
          />
        <//>
        ${
          canAdd &&
          html`
            <${Field} id="gateway-label" label="Name (optional)">
              <${Input}
                id="gateway-label"
                value=${label}
                onInput=${onLabel}
                placeholder=${new URL(found.address).host}
              />
            <//>
          `
        }
        ${
          found &&
          html`
            <${SignInChoice} found=${found} token=${token} onToken=${onToken} problem=${problem} busy=${busy} />
          `
        }
      <//>
    <//>
  `;
}

export function AddGateway({core, onClose}) {
  const [address, setAddress] = useState('');
  const [label, setLabel] = useState('');
  const [token, setToken] = useState('');
  const [step, setStep] = useState({found: null, problem: '', busy: false});
  // An answer for an address that was edited meanwhile is dropped.
  const ticket = useRef(0);

  const onAddress = (value) => {
    ticket.current += 1;
    setAddress(value);
    setToken('');
    setStep({found: null, problem: '', busy: false});
  };
  const run = async (action, found, done) => {
    const mine = ++ticket.current;
    setStep({found, problem: '', busy: true});
    try {
      const result = await action();
      if (mine === ticket.current) done(result);
    } catch (e) {
      if (mine === ticket.current) setStep({found, problem: problemText(e), busy: false});
    }
  };
  const check = () =>
    run(
      () => core.probe(address),
      null,
      (found) => setStep({found, problem: '', busy: false}),
    );
  const add = () => {
    const {found} = step;
    const sent = found.signIn === 'token' ? token : null;
    setToken('');
    run(() => core.add({address: found.address, label, auth: found.signIn, token: sent}), found, onClose);
  };
  return html`
    <${Overlay} onClose=${onClose}>
      <${AddGatewayView}
        ...${step}
        address=${address}
        label=${label}
        token=${token}
        onAddress=${onAddress}
        onLabel=${setLabel}
        onToken=${setToken}
        onSubmit=${step.found ? add : check}
        onClose=${onClose}
      />
    <//>
  `;
}
