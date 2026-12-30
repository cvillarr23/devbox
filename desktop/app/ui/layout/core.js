// The Rust core's layout commands (desktop/app/src/layout.rs). Only this file talks to it.
const tauri = () => window.__TAURI__.core;

export const core = {
  /** The saved layout as parsed JSON, or null, and a problem text when the file is there but can't be read. */
  load: () => tauri().invoke('layout'),
  /** Writes the whole layout. parseLayout has already checked what the file holds. */
  save: (layout) => tauri().invoke('layout_save', {layout}),
};
