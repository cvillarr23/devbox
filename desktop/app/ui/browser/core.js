// The Rust core's commands for the gateways' browsers (desktop/app/src/browser/commands.rs). Only this file
// talks to it.
const invoke = async (name, args, options) => window.__TAURI__.core.invoke(name, args, options);

/** Bytes are the screen's, and anything else is a state. Both come through one channel, so they keep their order. */
function receive(channel, {onBytes, onState}) {
  channel.onmessage = (message) => (message instanceof ArrayBuffer ? onBytes(message) : onState(message));
}

export const core = {
  /** Opens the screen of GATEWAY's browser and gives its number. Every state but `open` is its last. */
  async open(gateway, handlers) {
    const channel = new window.__TAURI__.core.Channel();
    receive(channel, handlers);
    return invoke('browser_open', {gateway, channel});
  },
  /** BYTES go as they are, and so the pane's number goes in a header. */
  send: (pane, bytes) => invoke('browser_send', bytes, {headers: {pane: String(pane)}}),
  close: (pane) => invoke('browser_close', {pane}),
  start: (gateway) => invoke('browser_start', {gateway}),
  stop: (gateway) => invoke('browser_stop', {gateway}),
  openPort: ({gateway, uid}, port) => invoke('port_open', {gateway, uid, port}),
};
