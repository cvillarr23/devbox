// window.kitHost over Tauri's IPC. Electron's preload gives the same object, so this does nothing there.
if (window.__TAURI__) (() => {
  const {invoke, Channel} = window.__TAURI__.core;
  const channel = (fn) => { const c = new Channel(); c.onmessage = (data) => fn(new Uint8Array(data)); return c; };
  window.kitHost = {
    config: () => invoke('config'),
    open: (id, slot, cols, rows, onData) => invoke('open', {id, slot, cols, rows, onData: channel(onData)}),
    write: (id, text) => invoke('write', {id, text}),
    resize: (id, cols, rows) => invoke('resize', {id, cols, rows}),
    flow: (id, on) => invoke('flow', {id, on}),
    close: (id) => invoke('close', {id}),
    raw: (mb, onData) => new Promise((resolve, reject) => {
      const take = channel(async (data) => { await onData(data); if (await invoke('raw_ack')) resolve(); });
      invoke('raw', {mb, onData: take}).catch(reject);
    }),
    emit: (message) => invoke('emit', {message}),
  };
})();
