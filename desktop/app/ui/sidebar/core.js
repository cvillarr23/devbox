// The Rust core's session commands (desktop/app/src/gateways/commands.rs). Only this file talks to it.
const tauri = () => window.__TAURI__.core;

export const core = {
  /** Calls SHOW with the sessions of every gateway now and after each change. */
  watch(show) {
    const channel = new (tauri().Channel)();
    channel.onmessage = show;
    return tauri().invoke('sessions_watch', {channel});
  },
  ack: ({gateway, uid}) => tauri().invoke('session_ack', {gateway, uid}),
};
