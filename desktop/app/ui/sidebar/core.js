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
  reconnect: ({gateway, uid}) => tauri().invoke('session_reconnect', {gateway, uid}),
  end: ({gateway, uid}) => tauri().invoke('session_end', {gateway, uid}),
  attention: ({gateway, uid}, request) => tauri().invoke('session_attention', {gateway, uid, request}),
  needs: ({gateway, uid}) => tauri().invoke('session_needs', {gateway, uid}),
  sessions: (gateway) => tauri().invoke('session_list', {gateway}),
};
