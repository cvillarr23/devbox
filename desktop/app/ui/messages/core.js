// The Rust core's commands for messages and a line for the agent. Only this file talks to them.
const invoke = (name, args) => window.__TAURI__.core.invoke(name, args);

export const core = {
  /** The messages of a session with the user, or with its child of the uid CHILD. */
  read: ({gateway, uid}, child = null) => invoke('messages_read', {gateway, uid, child}),
  /** MESSAGE is {to, kind, body, urgency?}. CHILD, a uid, replaces its `to`. */
  send: ({gateway, uid}, message, child = null) => invoke('message_send', {gateway, uid, child, message}),
  /** Resolves to {status, data}: what the gateway said. */
  input: ({gateway, uid}, text) => invoke('agent_input', {gateway, uid, text}),
};
