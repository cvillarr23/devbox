// The PM workspace's shared state: the page context, the tree the stream keeps, what is selected and
// the pane's boxes. Every workspace module reads and writes this one object.
export const M = window.devboxWorkspaceModel;

export const ws = {
  ctx: null,  // {pm, prefs, term, rail, pane, panel, tabs, leases, clientMode, showBrowser, hideBrowser, onMode}
  state: null,  // the tree, as M.reduce keeps it
  selected: null,
  mode: 'pm',  // pm | child | prompts | board | messages | new
  msgThread: null,
  lastText: {},  // what the child header was last drawn from
  seenOpen: 0,  // the newest shared-browser open the user has seen
  focusPrompt: null,
  leases: null, typingHolder: null,  // this tab's typing leases (ctx.leases, shared with the page's own terminal) and its holder id
  rail: null, pane: null, term: null,
  header: null, cards: null, queue: null, promptBox: null, needsBox: null, msgBox: null, boardBox: null,
  termBox: null, frameSlot: null, frameHost: null, frameNote: null, typingChip: null,
  linksBox: null, shellBox: null, shellFrame: null, shellTitle: null, formBox: null,
};

export const isPhone = () => matchMedia('(max-width:700px)').matches;

// Cards off: the terminal is where a prompt gets answered, so it stays shown even when hidden by pref.
export const cardsOn = () => M.cardsEnabled(ws.ctx.prefs.get('promptCards', 'auto'), ws.ctx.clientMode && ws.ctx.clientMode());

export const hideKey = () => 'ws.' + ws.ctx.pm + '.hideTerminal';
