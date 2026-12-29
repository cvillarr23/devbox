// "Report a problem", the pure part: which report sections are chosen and what the request asks for.
// The server builds and redacts every byte (POST /api/report); report-dialog.js shows its `body`
// exactly as the link carries it.
export const ALL = ['version', 'doctor', 'environment', 'sessions', 'errors'];
// Sessions and errors can name work projects, so they start unchecked unless one session was picked.
export const DEFAULTS = ['version', 'doctor', 'environment'];
export const LABELS = {
  version: 'devbox version and install',
  doctor: 'doctor: tools and confinement',
  environment: 'environment shape (names only)',
  sessions: 'session states',
  errors: 'recent errors',
};

export const initialState = (session) => ({
  session: session || null,
  names: false,
  title: '',
  selected: session ? ALL.slice() : DEFAULTS.slice(),
});
export const withSection = (selected, id, on) => ALL.filter((i) => (i === id ? on : selected.includes(i)));
export const requestBody = (state) => ({
  sections: state.selected,
  session: state.session,
  names: state.names,
  title: state.title,
});
export const needsClipboard = (preview) => typeof preview.full === 'string';

export const TOO_LONG =
  'Too long for a link: the issue gets this summary, and the full report is copied to your clipboard to paste below it.';
