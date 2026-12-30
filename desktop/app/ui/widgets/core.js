// The Rust core's commands for the widgets panel (desktop/app/src/widgets_panel.rs). Only this file talks to it.
const invoke = async (name, args) => window.__TAURI__.core.invoke(name, args);

export const core = {
  /** Resolves to {panel, widgets, meta, layouts} for the session with this gateway and uid. */
  open: ({gateway, uid}) => invoke('panel_open', {session: {gateway, uid}}),
  /** Resolves to {status, data}. PANEL names the session, so a request can't. */
  request: (panel, method, path, body) => invoke('panel_request', {panel, method, path, body: body ?? null}),
  copy: (text) => invoke('clipboard_write', {text}),
  settings: () => invoke('panel_settings'),
  saveSettings: (settings) => invoke('panel_settings_save', {settings}),
};
