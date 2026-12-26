const {contextBridge, ipcRenderer} = require('electron');
const sinks = new Map();
let rawSink = null;
ipcRenderer.on('data', (_e, id, data) => { const s = sinks.get(id); if (s) s(data); });
ipcRenderer.on('raw', async (_e, data) => { await rawSink(data); ipcRenderer.send('raw-ack'); });
contextBridge.exposeInMainWorld('kitHost', {
  config: () => ipcRenderer.invoke('config'),
  open: (id, slot, cols, rows, onData) => { sinks.set(id, onData); return ipcRenderer.invoke('open', id, slot, cols, rows); },
  write: (id, text) => ipcRenderer.send('write', id, text),
  resize: (id, cols, rows) => ipcRenderer.invoke('resize', id, cols, rows),
  flow: (id, on) => ipcRenderer.send('flow', id, on),
  close: (id) => { sinks.delete(id); return ipcRenderer.invoke('close', id); },
  raw: (mb, onData) => { rawSink = onData; return ipcRenderer.invoke('raw', mb); },
  emit: (msg) => ipcRenderer.send('emit', msg),
});
