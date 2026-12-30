// The Rust core's notification commands (desktop/app/src/attention.rs). Only this file talks to it.
const tauri = () => window.__TAURI__.core;

export const core = {
  focus: async (session) => tauri().invoke('attention_focus', {session}),
  settings: async () => tauri().invoke('notification_settings'),
  saveSettings: async (settings) => tauri().invoke('notification_settings_save', {settings}),
  permission: async () => tauri().invoke('notification_permission'),
};
