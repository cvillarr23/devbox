// The Rust core's startup settings and last-session commands. Only this file talks to them.
const tauri = () => window.__TAURI__.core;

export const core = {
  settings: () => tauri().invoke('startup_settings'),
  saveSettings: (settings) => tauri().invoke('startup_settings_save', {settings}),
  lastSession: () => tauri().invoke('last_session'),
  saveLastSession: (session) => tauri().invoke('last_session_save', {session}),
};
