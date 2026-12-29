// What the window says about gateways. The core sends kinds and facts; every sentence is here.

const PROBLEMS = {
  unauthorized: () => 'Unauthorized: the gateway refused this token.',
  'not-a-gateway': () => 'There is no devbox gateway at this address.',
  redirected: ({host}) =>
    `This address leads to a login page on ${host}, not to a gateway. Use an address that reaches the gateway directly.`,
  network: ({reason}) => `Can’t reach the gateway: ${reason}`,
  gateway: ({reason}) => `The gateway answered with an error: ${reason}`,
  invalid: ({reason}) => `That can’t be used: ${reason}`,
  'too-old': ({needs}) => `This gateway is too old for the app. Update devbox there to ${needs} or later.`,
  'already-added': ({label}) => `This gateway is in the list already, as ${label}.`,
  removed: () => 'This gateway is not in the list any more.',
  stale: () => 'This session changed in the meantime.',
  ended: () => 'This session has ended.',
  file: ({reason}) => `The list of gateways, gateways.toml, can’t be read or saved: ${reason}`,
  'token-left': ({reason}) =>
    `The gateway is removed, but its token is still in the keychain: ${reason}. Delete the “dev.devbox.desktop” item there yourself.`,
};

/** A refused command in words. Tauri itself rejects with a string. */
export function problemText(problem) {
  const say = problem && PROBLEMS[problem.kind];
  return say ? say(problem) : `Something went wrong in the app: ${problem?.message || problem}`;
}

const SIGN_IN_REASONS = {
  unauthorized: () => 'The gateway refused the token. It may have been changed.',
  'no-token': () => 'The keychain has no token for this gateway.',
  keychain: ({reason}) => `The keychain did not give the token: ${reason}`,
  invalid: ({reason}) => `The saved token can’t be used: ${reason}`,
};

export const clock = (seconds) =>
  new Date(seconds * 1000).toLocaleString([], {month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit'});

const sessionCount = (n) => `${n} session${n === 1 ? '' : 's'}`;

const STATUSES = {
  'opening-keychain': () => ({tone: 'soon', text: 'Waiting for the keychain'}),
  connecting: () => ({tone: 'soon', text: 'Connecting'}),
  connected: (status, {sessions}) => ({tone: 'done', text: `Connected · ${sessionCount(sessions)}`}),
  reconnecting: () => ({tone: 'soon', text: 'Reconnecting'}),
  offline: ({since, problem}) => ({
    tone: 'bad',
    text: `Offline since ${clock(since)}`,
    detail: problemText(problem),
  }),
  'sign-in-again': signInAgain,
  'too-old': (status) => ({tone: 'bad', text: 'Needs an update', detail: problemText(status)}),
};

/** A proxy gateway has no token to ask for: its proxy stopped letting the app in. */
function signInAgain({why}, {auth}) {
  if (auth === 'proxy')
    return {
      tone: 'waiting',
      text: 'Refused',
      detail: 'This gateway let the app in through its proxy, and now refuses it. Remove it and add it again.',
    };
  return {tone: 'waiting', text: 'Sign in again', detail: SIGN_IN_REASONS[why.kind](why), canSignIn: true};
}

/** {tone, text, detail?, canSignIn?} for a gateway's row. */
export const statusOf = (gateway) => STATUSES[gateway.status.kind](gateway.status, gateway);

const NOTICES = [
  [(g) => g.insecure, () => INSECURE],
  [(g) => !g.remembered, () => 'The keychain did not take the token, so it is kept until you quit the app.'],
  [
    (g) => !g.canAct,
    () =>
      'You see prompts here, but can’t answer them: this gateway takes answers only from people who sign in through Cloudflare Access.',
  ],
  [(g) => g.needsUpdate, (g) => `Terminals need devbox ${g.needsUpdate} or later on this gateway.`],
];

export const INSECURE =
  'This address is http://, so the token is sent unencrypted. Anyone on the network between can read it.';

/** What to know about a gateway that otherwise works. */
export const noticesOf = (gateway) => NOTICES.filter(([applies]) => applies(gateway)).map(([, say]) => say(gateway));

export const ACCESS =
  'This gateway signs people in through Cloudflare Access, which the app can’t do yet. If the gateway also has a port that takes its access token, enter that address.';

export const PROXY =
  'A proxy in front of this gateway signs people in, so there is nothing to enter. The gateway can’t tell the app from anyone else who comes through that proxy.';

/** What the system asks about a saved token, or '' where it doesn't ask. */
export function keychainHint(userAgent) {
  if (!/Macintosh/.test(userAgent)) return 'Saved in your keyring, never in a file.';
  return 'Saved in the macOS Keychain, never in a file. After each update of the app, macOS asks once per gateway whether the app may read it. Choose Always Allow.';
}
