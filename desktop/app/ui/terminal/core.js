// The Rust core's terminal commands (desktop/app/src/terminal/commands.rs). Only this file talks to it.
const tauri = () => window.__TAURI__.core;

/** Bytes are output, and anything else is a state. Both come through one channel, so they keep their order. */
function receive(channel, {onOutput, onState}) {
  channel.onmessage = (message) =>
    message instanceof ArrayBuffer ? onOutput(new Uint8Array(message)) : onState(message);
}

export const core = {
  /** Opens a session's terminal and gives the pane's number. The handlers are called until `close`. */
  async open({gateway, uid, columns, rows}, handlers) {
    const channel = new (tauri().Channel)();
    receive(channel, handlers);
    return tauri().invoke('terminal_open', {gateway, uid, columns, rows, channel});
  },
  input: (pane, text) => tauri().invoke('terminal_input', {pane, text}),
  resize: (pane, {columns, rows}) => tauri().invoke('terminal_resize', {pane, columns, rows}),
  pause: (pane, connection, paused) => tauri().invoke('terminal_pause', {pane, connection, paused}),
  show: (pane, shown) => tauri().invoke('terminal_show', {pane, shown}),
  reconnect: ({gateway, uid}) => tauri().invoke('terminal_reconnect', {gateway, uid}),
  takeTyping: ({gateway, uid}, holder) => tauri().invoke('typing_take', {gateway, uid, holder}),
  releaseTyping: ({gateway, uid}, holder) => tauri().invoke('typing_release', {gateway, uid, holder}),
  settings: async () => tauri().invoke('terminal_settings'),
  saveSettings: (settings) => tauri().invoke('terminal_settings_save', {settings}),
  copy: (text) => tauri().invoke('clipboard_write', {text}),
  clipboard: () => tauri().invoke('clipboard_read'),
  close: (pane) => tauri().invoke('terminal_close', {pane}),
};
