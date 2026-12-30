// The Rust core's command for the app as a whole (desktop/app/src/menu_bar.rs). Only this file talks to it.
export const core = {
  quit: async () => window.__TAURI__.core.invoke('app_quit'),
};
