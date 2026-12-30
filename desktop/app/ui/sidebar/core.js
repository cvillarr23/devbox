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
  message: ({gateway, uid}, message) => tauri().invoke('message_send', {gateway, uid, child: null, message}),
  needs: ({gateway, uid}) => tauri().invoke('session_needs', {gateway, uid}),
  sessions: (gateway) => tauri().invoke('session_list', {gateway}),
  sessionCreate: (gateway, request) => tauri().invoke('session_create', {gateway, request}),
  sessionSpawn: (gateway, parent, request) => tauri().invoke('session_spawn', {gateway, parent, request}),
  environments: (gateway) => tauri().invoke('gateway_environments', {gateway}),
  providers: (gateway) => tauri().invoke('gateway_providers', {gateway}),
  providerModels: (gateway, provider, agent, environment) =>
    tauri().invoke('provider_models', {gateway, provider, agent, environment}),
  providerSpend: (gateway, provider, environment) => tauri().invoke('provider_spend', {gateway, provider, environment}),
};
