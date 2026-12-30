// The Rust core's keymap command. Only this file talks to it.
const tauri = () => window.__TAURI__?.core;

export const keymapCore = {
  read: () => tauri().invoke('keymap_read'),
};
