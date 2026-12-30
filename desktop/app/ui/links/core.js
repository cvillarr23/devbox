// The Rust core's commands for links (desktop/app/src/links.rs). Only this file talks to it.
const invoke = async (name, args) => window.__TAURI__.core.invoke(name, args);

export const core = {
  /** SESSIONS are the {gateway, uid} of the sessions in a pane. */
  shown: (sessions) => invoke('links_shown', {sessions}),
  /** Resolves to what became of the link, or to null when it isn't this app's to open. */
  open: ({gateway, uid}, id) => invoke('link_open', {session: {gateway, uid}, id}),
  copy: (text) => invoke('clipboard_write', {text}),
  settings: () => invoke('link_settings'),
  saveSettings: (settings) => invoke('link_settings_save', {settings}),
};
