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
    id: 'session.new',
    title: 'New session',
    group: 'Sessions',
    keywords: ['new', 'start', 'session'],
    defaults: {mac: 'meta+n', linux: 'ctrl+shift+n'},
    run: (ctx) => ctx?.newSession?.(),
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
