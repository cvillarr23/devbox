// Every action the app can run from a key, the palette or the help sheet. No DOM, so node tests cover it.

const ARROWS = ['left', 'right', 'up', 'down'];

const layoutCommand = ({id, title, group = 'Panes', defaults, keywords = [], command}) => ({
  id,
  title,
  group,
  keywords,
  defaults,
  available: (ctx) => !!ctx?.panesVisible,
  run: (ctx) => ctx?.layout?.(command),
});

const hasSession = (ctx) => !!ctx?.currentSession;
const hasNode = (ctx) => !!ctx?.currentSession?.node;
const hasMenu = (id) => (ctx) => !!ctx?.currentMenuIds?.includes(id);

const sessionCommand = ({id, title, group = 'Session', defaults = {}, keywords = [], available = hasSession, run}) => ({
  id,
  title,
  group,
  keywords,
  defaults,
  available,
  run,
});

const arrows = (id, title, group, mac, linux, command) =>
  ARROWS.map((direction) =>
    layoutCommand({
      id: `${id}-${direction}`,
      title: `${title} ${direction}`,
      group,
      keywords: [title.toLowerCase(), direction],
      defaults: {mac: `${mac}+arrow${direction}`, linux: `${linux}+arrow${direction}`},
      command: command(direction),
    }),
  );

const tabs = Array.from({length: 9}, (_, index) =>
  layoutCommand({
    id: `layout.tab-${index + 1}`,
    title: `Go to tab ${index + 1}`,
    group: 'Tabs',
    keywords: ['tab', 'go', String(index + 1)],
    defaults: {mac: `meta+${index + 1}`, linux: `alt+${index + 1}`},
    command: {name: 'tab-to', to: index},
  }),
);

export const COMMANDS = [
  layoutCommand({
    id: 'layout.split-right',
    title: 'Split right',
    keywords: ['split', 'right', 'pane'],
    defaults: {mac: 'meta+d', linux: 'ctrl+shift+d'},
    command: {name: 'split', to: 'right'},
  }),
  layoutCommand({
    id: 'layout.split-down',
    title: 'Split down',
    keywords: ['split', 'down', 'bottom', 'pane'],
    defaults: {mac: 'meta+shift+d', linux: 'ctrl+shift+s'},
    command: {name: 'split', to: 'bottom'},
  }),
  // Cmd+W is the window menu's.
  layoutCommand({
    id: 'layout.close',
    title: 'Close pane',
    keywords: ['close', 'pane'],
    defaults: {mac: 'meta+shift+w', linux: 'ctrl+shift+w'},
    command: {name: 'close'},
  }),
  layoutCommand({
    id: 'layout.zoom',
    title: 'Zoom pane',
    keywords: ['zoom', 'maximise', 'maximize', 'pane'],
    defaults: {mac: 'meta+shift+enter', linux: 'ctrl+shift+enter'},
    command: {name: 'zoom'},
  }),
  ...arrows('layout.focus', 'Focus', 'Panes', 'meta+alt', 'ctrl+shift', (direction) => ({
    name: 'focus',
    to: direction,
  })),
  ...arrows('layout.swap', 'Swap', 'Panes', 'meta+alt+shift', 'ctrl+shift+alt', (direction) => ({
    name: 'swap',
    to: direction,
  })),
  ...arrows('layout.resize', 'Resize', 'Panes', 'meta+ctrl', 'alt+shift', (direction) => ({
    name: 'resize',
    to: direction,
  })),
  layoutCommand({
    id: 'layout.new-tab',
    title: 'New tab',
    group: 'Tabs',
    keywords: ['tab', 'new'],
    defaults: {mac: 'meta+t', linux: 'ctrl+shift+t'},
    command: {name: 'new-tab'},
  }),
  layoutCommand({
    id: 'layout.move-to-new-tab',
    title: 'Move to a new tab',
    group: 'Tabs',
    keywords: ['tab', 'move', 'new'],
    defaults: {mac: 'meta+shift+t', linux: 'ctrl+shift+m'},
    command: {name: 'to-new-tab'},
  }),
  layoutCommand({
    id: 'layout.tab-prev',
    title: 'Previous tab',
    group: 'Tabs',
    keywords: ['tab', 'previous', 'left'],
    defaults: {mac: 'meta+shift+bracketleft', linux: 'ctrl+pageup'},
    command: {name: 'tab', to: -1},
  }),
  layoutCommand({
    id: 'layout.tab-next',
    title: 'Next tab',
    group: 'Tabs',
    keywords: ['tab', 'next', 'right'],
    defaults: {mac: 'meta+shift+bracketright', linux: 'ctrl+pagedown'},
    command: {name: 'tab', to: 1},
  }),
  ...tabs,
  {
    id: 'app.palette',
    title: 'Command palette',
    group: 'App',
    keywords: ['commands', 'search', 'actions'],
    defaults: {mac: 'meta+shift+p', linux: 'ctrl+shift+p'},
    run: (ctx) => ctx?.openPalette?.(),
  },
  {
    id: 'app.session-switcher',
    title: 'Session switcher',
    group: 'Sessions',
    keywords: ['switch', 'sessions', 'search', 'go to'],
    defaults: {mac: 'meta+k', linux: 'ctrl+shift+k'},
    run: (ctx) => ctx?.openSwitcher?.(),
  },
  {
    id: 'session.new',
    title: 'New session',
    group: 'Sessions',
    keywords: ['new', 'start', 'session'],
    defaults: {mac: 'meta+n', linux: 'ctrl+shift+n'},
    run: (ctx) => ctx?.newSession?.(),
  },
  {
    id: 'session.spawn-prompt',
    title: 'Spawn with a prompt',
    group: 'Sessions',
    keywords: ['new', 'start', 'prompt', 'agent', 'session'],
    run: (ctx) => ctx?.spawnPrompt?.(),
  },
  {
    id: 'session.next-attention',
    title: 'Next waiting session',
    group: 'Sessions',
    keywords: ['next', 'waiting', 'unread', 'attention'],
    defaults: {mac: 'meta+j', linux: 'ctrl+shift+j'},
    run: (ctx) => ctx?.nextAttention?.(),
  },
  {
    id: 'session.newest-attention',
    title: 'Newest attention item',
    group: 'Sessions',
    keywords: ['newest', 'latest', 'waiting', 'attention'],
    defaults: {mac: 'meta+shift+j', linux: 'ctrl+shift+alt+j'},
    run: (ctx) => ctx?.newestAttention?.(),
  },
  sessionCommand({
    id: 'session.add-child',
    title: 'Add a child session',
    keywords: ['new', 'child', 'pm', 'session'],
    available: (ctx) => hasNode(ctx) && ctx.currentSession.node.kind !== 'shell',
    run: (ctx) => ctx?.addChild?.(),
  }),
  sessionCommand({
    id: 'session.kill',
    title: 'Kill session',
    keywords: ['kill', 'end', 'stop', 'close'],
    available: hasSession,
    run: (ctx) => ctx?.killSession?.(),
  }),
  sessionCommand({
    id: 'session.reconnect',
    title: 'Restart session',
    keywords: ['restart', 'reconnect', 'reload'],
    available: hasSession,
    run: (ctx) => ctx?.reconnectSession?.(),
  }),
  sessionCommand({
    id: 'session.open-new-tab',
    title: 'Open in new tab',
    keywords: ['open', 'tab', 'new'],
    available: hasSession,
    run: (ctx) => ctx?.openInNewTab?.(),
  }),
  sessionCommand({
    id: 'session.open-with-children',
    title: 'Open PM with its children',
    keywords: ['open', 'children', 'tree', 'pm'],
    available: (ctx) => hasNode(ctx) && !!ctx.currentSession.node.children?.length,
    run: (ctx) => ctx?.openWithChildren?.(),
  }),
  sessionCommand({
    id: 'session.mark-seen',
    title: 'Mark session as seen',
    keywords: ['seen', 'unread', 'attention'],
    available: (ctx) => hasNode(ctx) && ctx.currentSession.unseen,
    run: (ctx) => ctx?.markSeen?.(),
  }),
  sessionCommand({
    id: 'session.mark-unseen',
    title: 'Mark session as unseen',
    keywords: ['unseen', 'seen', 'attention'],
    available: hasMenu('unseen'),
    run: (ctx) => ctx?.markUnseen?.(),
  }),
  sessionCommand({
    id: 'session.dismiss',
    title: 'Dismiss session attention',
    keywords: ['dismiss', 'attention', 'clear'],
    available: hasMenu('dismiss'),
    run: (ctx) => ctx?.dismissAttention?.(),
  }),
  sessionCommand({
    id: 'session.snooze-1h',
    title: 'Snooze session for 1 hour',
    keywords: ['snooze', 'attention', 'later', 'hour'],
    available: hasMenu('snooze-1h'),
    run: (ctx) => ctx?.snoozeAttention?.('1h'),
  }),
  sessionCommand({
    id: 'session.snooze-tomorrow',
    title: 'Snooze session until tomorrow',
    keywords: ['snooze', 'attention', 'later', 'tomorrow'],
    available: hasMenu('snooze-tomorrow'),
    run: (ctx) => ctx?.snoozeAttention?.('tomorrow'),
  }),
  sessionCommand({
    id: 'session.snooze-next',
    title: 'Snooze session until next event',
    keywords: ['snooze', 'attention', 'later', 'event'],
    available: hasMenu('snooze-next'),
    run: (ctx) => ctx?.snoozeAttention?.('next'),
  }),
  sessionCommand({
    id: 'session.nudge',
    title: 'Nudge session',
    keywords: ['nudge', 'message', 'send', 'stuck'],
    available: hasMenu('nudge'),
    run: (ctx) => ctx?.nudge?.(),
  }),
  sessionCommand({
    id: 'session.tell-pm',
    title: 'Tell PM',
    keywords: ['tell', 'pm', 'parent', 'message', 'done'],
    available: hasMenu('tellPm'),
    run: (ctx) => ctx?.tellPm?.(),
  }),
  sessionCommand({
    id: 'session.messages',
    title: 'Toggle messages',
    keywords: ['messages', 'message', 'conversation', 'prompts', 'terminal'],
    available: (ctx) => hasSession(ctx) && ctx.currentSession.node.kind !== 'shell',
    run: (ctx) => ctx?.toggleMessages?.(),
  }),
  {
    id: 'sidebar.focus',
    title: 'Focus the sidebar',
    group: 'App',
    keywords: ['sidebar', 'focus'],
    defaults: {mac: 'meta+shift+e', linux: 'ctrl+shift+e'},
    run: (ctx) => ctx?.focusSidebar?.(),
  },
  {
    id: 'window.toggle-sidebar',
    title: 'Toggle the sidebar',
    group: 'App',
    keywords: ['sidebar', 'toggle', 'show', 'hide'],
    defaults: {mac: 'meta+shift+b', linux: 'ctrl+shift+b'},
    run: (ctx) => ctx?.toggleSidebar?.(),
  },
  {
    id: 'window.toggle-widgets',
    title: 'Fold or unfold the widgets',
    group: 'App',
    keywords: ['widgets', 'panel', 'toggle', 'fold', 'needs', 'todo', 'notes'],
    defaults: {mac: 'meta+alt+b', linux: 'ctrl+alt+b'},
    available: (ctx) => !!ctx?.toggleWidgets,
    run: (ctx) => ctx?.toggleWidgets?.(),
  },
  {
    id: 'window.shortcuts',
    title: 'Keyboard shortcuts',
    group: 'App',
    keywords: ['keys', 'keymap', 'help', 'shortcuts'],
    defaults: {mac: 'meta+shift+slash', linux: 'ctrl+shift+slash'},
    run: (ctx) => ctx?.openShortcuts?.(),
  },
  {
    id: 'view.overview',
    title: 'Open the Overview',
    group: 'App',
    keywords: ['overview', 'home'],
    defaults: {},
    run: (ctx) => ctx?.openOverview?.(),
  },
  {
    id: 'view.browser',
    title: 'Open the browser',
    group: 'App',
    keywords: ['browser', 'chrome', 'web', 'page', 'pane'],
    defaults: {},
    available: (ctx) => !!ctx?.browser,
    run: (ctx) => ctx?.browser && ctx.openBrowser?.(ctx.browser),
  },
  {
    id: 'view.settings',
    title: 'Open settings',
    group: 'App',
    keywords: ['settings', 'preferences'],
    defaults: {mac: 'meta+comma', linux: 'ctrl+comma'},
    run: (ctx) => ctx?.openSettings?.(),
  },
];

export const COMMAND_BY_ID = new Map(COMMANDS.map((command) => [command.id, command]));

/** The layout part of the window's command context: fresh windows still have layout keys. */
export const layoutContext = (uncovered, panes) => ({
  panesVisible: !!uncovered,
  layout: (command) => {
    if (!uncovered) return;
    panes.runLayout(command);
  },
});

/** The commands the palette can run in CTX. */
export const availableCommands = (ctx) => COMMANDS.filter((command) => !command.available || command.available(ctx));
