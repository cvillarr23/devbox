// The Rust core's gateway commands (desktop/app/src/gateways/commands.rs). Only this file talks to it.
const tauri = () => window.__TAURI__.core;

export const core = {
  /** Calls SHOW with every gateway now and after each change. */
  watch(show) {
    const channel = new (tauri().Channel)();
    channel.onmessage = show;
    return tauri().invoke('gateways_watch', {channel});
  },
  probe: (address) => tauri().invoke('gateway_probe', {address}),
  add: ({address, label, auth, token}) => tauri().invoke('gateway_add', {address, label, auth, token}),
  signIn: (id, token) => tauri().invoke('gateway_sign_in', {id, token}),
  remove: (id) => tauri().invoke('gateway_remove', {id}),
};
