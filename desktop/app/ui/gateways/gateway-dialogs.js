// The dialogs for a gateway in the list: a new token, and removing it.
import {html, useRef, useState, Button, Modal, Overlay} from 'devbox/ui';
import {INSECURE, problemText} from './gateways-model.js';
import {DialogForm, TokenField} from './token-field.js';

const FORM = 'sign-in-gateway';

/** Runs a command: {busy, problem, run}. One at a time, and a failure can be tried again. */
function useCommand() {
  const [state, setState] = useState({busy: false, problem: null});
  const running = useRef(false);
  const run = async (action, done) => {
    if (running.current) return;
    running.current = true;
    setState({busy: true, problem: null});
    try {
      await action();
      done();
    } catch (problem) {
      setState({busy: false, problem});
    } finally {
      running.current = false;
    }
  };
  return {...state, run};
}

export function SignInAgain({core, gateway, onClose}) {
  const [token, setToken] = useState('');
  const {busy, problem, run} = useCommand();
  const signIn = () => {
    if (!token.trim()) return;
    setToken('');
    run(() => core.signIn(gateway.id, token), onClose);
  };
  const footer = html`
    <${Button} variant="ghost" onClick=${onClose}>Cancel<//>
    <${Button} variant="primary" type="submit" form=${FORM} loading=${busy} disabled=${!token.trim()}>Sign in<//>
  `;
  return html`
    <${Overlay} onClose=${onClose}>
      <${Modal} title=${`Sign in to ${gateway.label}`} sub=${gateway.address} onClose=${onClose} footer=${footer}>
        <${DialogForm} id=${FORM} action=${signIn}>
          ${
            gateway.insecure &&
            html`
              <p class="dx-note err">${INSECURE}</p>
            `
          }
          <${TokenField} value=${token} onInput=${setToken} error=${problem && problemText(problem)} disabled=${busy} />
        <//>
      <//>
    <//>
  `;
}

export function RemoveGateway({core, gateway, onClose}) {
  const {busy, problem, run} = useCommand();
  // The gateway is gone already, so there is nothing to try again.
  const isGone = problem?.kind === 'token-left' || problem?.kind === 'removed';
  const footer = isGone
    ? html`
        <${Button} variant="primary" onClick=${onClose}>Close<//>
      `
    : html`
        <${Button} variant="ghost" onClick=${onClose}>Cancel<//>
        <${Button} variant="danger" loading=${busy} onClick=${() => run(() => core.remove(gateway.id), onClose)}>
          Remove
        <//>
      `;
  return html`
    <${Overlay} onClose=${onClose}>
      <${Modal} title=${`Remove ${gateway.label}?`} sub=${gateway.address} onClose=${onClose} footer=${footer}>
        ${
          problem
            ? html`
                <p class="dx-note err" role="alert">${problemText(problem)}</p>
              `
            : html`
                <p class="dx-note">
                  ${gateway.auth === 'token' ? 'Its token is deleted from the keychain. ' : ''}The sessions on the
                  gateway go on.
                </p>
              `
        }
      <//>
    <//>
  `;
}
