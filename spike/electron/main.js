// Electron host for the kit's page, and for the dashboard's own terminal page (cfg.mode === 'dashboard').
const {app, BrowserWindow, ipcMain, session} = require('electron');
const {readFileSync, existsSync} = require('node:fs');
const path = require('node:path');
const WebSocket = require('ws');

const cfg = JSON.parse(readFileSync(0, 'utf8').split('\n')[0]);
const PAGE = existsSync(path.join(__dirname, 'page')) ? path.join(__dirname, 'page') : path.join(__dirname, '../page/dist');
const emit = (msg) => process.stdout.write(JSON.stringify(msg) + '\n');
const socks = new Map();
app.setPath('userData', path.join(app.getPath('temp'), 'kit-electron-' + process.pid));

function open(win, id, slot, cols, rows) {
  const ws = new WebSocket(cfg.url.replace(/^http/, 'ws') + `/s/${slot}/ws`, ['tty'], {headers: {Authorization: 'Bearer ' + cfg.token, Origin: cfg.url}});
  socks.set(id, ws);
  ws.on('message', (data) => { if (data[0] === 48 && !win.isDestroyed()) win.webContents.send('data', id, data.subarray(1)); });
  return new Promise((resolve, reject) => {
    ws.on('error', () => reject(new Error('terminal connection failed')));
    ws.on('open', () => { ws.send(JSON.stringify({AuthToken: '', columns: cols, rows})); resolve(); });
  });
}

// Coloured log-like lines, the same generator as the Rust hosts.
function rawChunk() {
  let s = '';
  for (let i = 0; s.length < 65536; i++) s += `\x1b[3${i % 8}m${String(i).padStart(8, '0')}\x1b[0m the quick brown fox jumps over the lazy dog \x1b[1mbold\x1b[0m 0123456789\r\n`;
  return Buffer.from(s.slice(0, 65536));
}

async function raw(win, mb) {
  const chunk = rawChunk(), total = Math.ceil(mb * 1e6 / chunk.length);
  let sent = 0, acked = 0;
  await new Promise((resolve) => {
    const push = () => { while (sent < total && sent - acked < 16) { win.webContents.send('raw', chunk); sent++; } };
    const onAck = () => { acked++; if (acked === total) { ipcMain.off('raw-ack', onAck); resolve(); } else push(); };
    ipcMain.on('raw-ack', onAck);
    push();
  });
}

const WINDOW = {width: 1280, height: 860, alwaysOnTop: true, webPreferences: {backgroundThrottling: false}};

function pageWindow() {
  const win = new BrowserWindow({...WINDOW, webPreferences: {...WINDOW.webPreferences, preload: path.join(__dirname, 'preload.js')}});
  ipcMain.handle('config', () => ({slots: cfg.slots, renderer: cfg.renderer, steps: cfg.steps, raw_mb: cfg.raw_mb, idle_seconds: cfg.idle_seconds}));
  ipcMain.handle('open', (_e, ...a) => open(win, ...a));
  ipcMain.on('write', (_e, id, text) => socks.get(id)?.send(Buffer.from('0' + text)));
  ipcMain.handle('resize', (_e, id, columns, rows) => socks.get(id)?.send(Buffer.from('1' + JSON.stringify({columns, rows}))));
  ipcMain.on('flow', (_e, id, on) => socks.get(id)?.send(Buffer.from(on ? '3' : '2')));
  ipcMain.handle('close', (_e, id) => { socks.get(id)?.close(); socks.delete(id); });
  ipcMain.handle('raw', (_e, mb) => raw(win, mb));
  ipcMain.on('emit', (_e, msg) => { emit(msg); if (msg.done) app.quit(); });
  win.loadFile(path.join(PAGE, 'index.html'));
}

// The dashboard's terminal as it is today: ttyd's page from the gateway, with the benchmark added to it.
async function dashboardWindow() {
  const auth = (details, done) => done({requestHeaders: {...details.requestHeaders, ...(details.url.startsWith(cfg.url) || details.url.startsWith(cfg.url.replace(/^http/, 'ws')) ? {Authorization: 'Bearer ' + cfg.token} : {})}});
  session.defaultSession.webRequest.onBeforeSendHeaders(auth);
  const win = new BrowserWindow(WINDOW), bench = readFileSync(path.join(PAGE, 'bench.js'), 'utf8');
  const measure = async (slot, name) => {
    await win.loadURL(`${cfg.url}/s/${slot}/`);
    await win.webContents.executeJavaScript(bench + ';0');
    return win.webContents.executeJavaScript(`(async()=>{while(!window.term)await kitBench.sleep(100);return kitBench.${name}({term:window.term,slot:${slot},type:(s)=>window.term.input(s)})})()`);
  };
  for (const [i, name] of ['echo', 'flood'].entries()) {
    if (cfg.steps && !cfg.steps.includes(name)) continue;
    emit({result: {[name]: await measure(cfg.slots[i], name).catch((e) => ({error: e.message}))}});
  }
  emit({done: true});
  app.quit();
}

app.whenReady().then(() => {
  emit({result: {versions: {electron: process.versions.electron, chromium: process.versions.chrome}, gpu: app.getGPUFeatureStatus().webgl}});
  return cfg.mode === 'dashboard' ? dashboardWindow() : pageWindow();
}).catch((e) => { emit({error: e.message, done: true}); app.quit(); });
