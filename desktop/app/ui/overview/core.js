// The Rust core's startup settings commands. Only this file talks to them.
const tauri = () => window.__TAURI__.core;

export const core = {
  settings: () => tauri().invoke('startup_settings'),
  saveSettings: (settings) => tauri().invoke('startup_settings_save', {settings}),
};
