// Runs every scenario in a host window. The host gives window.kitHost: {config, open, write, resize, close, raw, emit}.
(async () => {
  const B = window.kitBench, host = window.kitHost, root = document.getElementById('panes');
  const cfg = await host.config();
  const OPTIONS = {fontFamily: 'Menlo, "DejaVu Sans Mono", monospace', fontSize: 13, scrollback: 1000, allowProposedApi: true};
  let next = 0, glInfo = null;

  function addWebgl(term) {
    const gl = new window.WebglAddon.WebglAddon();
    term.loadAddon(gl);  // throws without WebGL2
    if (glInfo) return;
    const ctx = [...term.element.querySelectorAll('canvas')].map((c) => c.getContext('webgl2')).find(Boolean);
    const ext = ctx && ctx.getExtension('WEBGL_debug_renderer_info');
    glInfo = ctx ? String(ctx.getParameter(ext ? ext.UNMASKED_RENDERER_WEBGL : ctx.RENDERER)) : 'unknown';
  }

  // Writes to the terminal, and pauses the session's output while more than HIGH batches wait to be drawn.
  // The limits are those of ttyd's own page.
  function paced(p, batch = 100000, high = 10, low = 4) {
    let written = 0, waiting = 0, paused = false;
    const pause = (on) => { if (paused !== on) { paused = on; host.flow(p.id, !on); } };
    return (data) => {
      written += data.byteLength;
      if (written <= batch) { p.term.write(data); return; }
      written = 0;
      waiting++;
      p.term.write(data, () => { waiting--; if (waiting < low) pause(false); });
      if (waiting > high) pause(true);
    };
  }

  // One terminal on SLOT; slot null gives a bare terminal with no session.
  async function pane(slot, cols, rows, gl = true) {
    const el = root.appendChild(document.createElement('div'));
    const term = new window.Terminal({...OPTIONS, cols, rows});
    term.open(el);
    if (gl && cfg.renderer === 'webgl') addWebgl(term);
    const p = {term, id: ++next, slot, el};
    p.attach = (onData = paced(p)) => host.open(p.id, slot, term.cols, term.rows, onData);
    p.type = (text) => host.write(p.id, text);
    if (slot !== null) term.onData(p.type);  // typing, and the terminal's own answers to queries
    p.detach = () => host.close(p.id);
    p.remove = async () => { if (slot !== null) await p.detach(); term.dispose(); el.remove(); };
    if (slot !== null) await p.attach();
    return p;
  }

  // Bytes straight from the host to the terminal view: no gateway, no Zellij.
  async function raw() {
    const p = await pane(null, 140, 45), stop = B.watchFrames(), t0 = performance.now();
    let bytes = 0;
    await host.raw(cfg.raw_mb, (data) => new Promise((done) => { bytes += data.byteLength; p.term.write(data, done); }));
    const seconds = (performance.now() - t0) / 1000;
    const out = {mb: Math.round(bytes / 1e6), seconds: Math.round(seconds * 10) / 10, mb_per_s: Math.round(bytes / 1e5 / seconds) / 10, worst_frame_ms: stop()};
    await p.remove();
    return out;
  }

  const text = (p) => B.screen(p.term).join('\n').trimEnd();

  // Detaches, waits, attaches again: time until the screen matches what it was.
  async function reattach(p, times = 10) {
    await B.run(p, 'KIT-REATTACH-MARK');
    const before = text(p), took = [];
    let wrong = 0;
    for (let i = 0; i < times; i++) {
      await p.detach();
      await B.sleep(700);
      let fresh = false;
      const same = B.rendered(p.term, () => fresh && text(p) === before, 5000), t0 = performance.now();
      await p.attach((d) => { if (!fresh) { fresh = true; p.term.reset(); } p.term.write(d); });
      const t1 = await same;
      if (t1 === null) wrong++; else took.push(t1 - t0);
      await B.sleep(300);
    }
    return {...B.percentiles(took), wrong};
  }

  const lastSize = (p) => { const m = [...B.screen(p.term).join('\n').matchAll(/SZ (\d+) (\d+)/g)].pop(); return m && [Number(m[1]), Number(m[2])]; };

  // After each resize the shell must report the new size, and a fresh attach must draw the same screen.
  async function resize(p, times = 20) {
    await B.fullscreen(p);
    await B.run(p, "clear; sh -c 'trap \"echo SZ \\$(stty size)\" WINCH; echo SZ $(stty size); while :; do sleep 0.1; done'", 1500);
    const first = lastSize(p);
    if (!first) return {error: 'the shell did not report its size'};
    const dr = p.term.rows - first[0], dc = p.term.cols - first[1];
    let mismatched = 0;
    for (let i = 0; i < times; i++) {
      const cols = 80 + (i * 37) % 70, rows = 24 + (i * 17) % 22, want = [rows - dr, cols - dc];
      p.term.resize(cols, rows);
      await host.resize(p.id, cols, rows);
      const ok = await Promise.race([B.rendered(p.term, () => String(lastSize(p)) === String(want), 3000), B.sleep(3100).then(() => null)]);
      if (ok === null && String(lastSize(p)) !== String(want)) mismatched++;
    }
    await B.sleep(1000);
    const live = text(p);
    await p.detach();
    p.term.reset();
    await p.attach();
    await B.settled(p.term);
    const stale = text(p) !== live;
    p.type('\x03');
    return {times, mismatched, stale_screen: stale};
  }

  // Eight quiet panes on screen while the runner samples CPU and memory.
  async function idle() {
    root.style.gridTemplateColumns = 'repeat(4, minmax(0, 1fr))';
    const panes = await Promise.all(cfg.slots.map((slot) => pane(slot, 80, 24)));
    try {
      await everyPane(panes, quietShell);
      await B.sleep(3000);
      host.emit({mark: 'idle', seconds: cfg.idle_seconds});
      await B.sleep(cfg.idle_seconds * 1000 + 500);
    } finally { await closeQuiet(panes); }
    return {panes: panes.length};
  }

  // Waits for all of them, also when one fails, so nothing is still typing when the panes are closed.
  async function everyPane(panes, fn) {
    const failed = (await Promise.allSettled(panes.map(fn))).find((r) => r.status === 'rejected');
    if (failed) throw failed.reason;
  }

  // The next steps use the same sessions, so their shells are freed and no small pane stays attached.
  async function closeQuiet(panes) {
    for (const p of panes) p.type('\x03');
    await B.sleep(500);
    await Promise.all(panes.map((p) => p.remove()));
    root.style.gridTemplateColumns = '';
  }

  async function sampled(name) {
    await B.sleep(3000);
    host.emit({mark: 'idle', name, seconds: cfg.idle_seconds});
    await B.sleep(cfg.idle_seconds * 1000 + 500);
  }

  async function quietShell(p) { await B.fullscreen(p); await B.run(p, 'clear; cat >/dev/null'); }

  // Shows a background pane in place of CURRENT: time until its first draw.
  async function show(p, current) {
    const drawn = B.rendered(p.term, () => true, 5000), t0 = performance.now();
    current.el.style.display = 'none';
    p.el.style.display = '';
    if (cfg.renderer === 'webgl') addWebgl(p.term);
    const t1 = await drawn;
    return t1 === null ? null : t1 - t0;
  }

  // One pane on screen, first alone and then with every other session connected behind it.
  // A background terminal reads its output but has no renderer until it's shown.
  async function background() {
    const [first, ...rest] = cfg.slots;
    const front = await pane(first, 140, 45);
    await quietShell(front);
    await sampled('load_alone');
    const behind = await Promise.all(rest.map((slot) => pane(slot, 140, 45, false)));
    await Promise.all(behind.map(quietShell));
    for (const p of behind) p.el.style.display = 'none';
    await sampled('load_with_background');
    const took = [];
    let current = front;
    for (const p of behind.slice(0, 10)) { took.push(await show(p, current)); current = p; await B.sleep(300); }
    for (const p of [front, ...behind]) p.type('\x03');
    await B.sleep(500);
    await Promise.all([front, ...behind].map((p) => p.remove()));
    return {sessions: behind.length, show: B.percentiles(took.filter((t) => t !== null)), not_drawn: took.filter((t) => t === null).length};
  }

  // Ctrl+Shift+C on Linux, which no webview offers by itself. Cmd+C on a Mac needs nothing.
  function copyShortcut(term) {
    term.attachCustomKeyEventHandler((event) => {
      if (!(event.ctrlKey && event.shiftKey && event.code === 'KeyC')) return true;
      event.preventDefault();
      if (event.type === 'keydown' && term.hasSelection()) copyText(term);
      return false;
    });
  }

  // Through a text field of its own: a webview copies only what the page itself has selected.
  function copyText(term) {
    const field = document.body.appendChild(document.createElement('textarea'));
    field.value = term.getSelection();
    field.select();
    document.execCommand('copy');
    field.remove();
    term.focus();
  }

  // For the checks by hand. Runs until the window is closed.
  async function manual() {
    const p = await pane(cfg.slots[0], 140, 45);
    await B.fullscreen(p);
    await B.run(p, "clear; printf '┌──────┐  -> => != ===  日本語テスト  👩‍💻 🚀  \\ue0b0\\n│ kit  │  \\033[1mbold\\033[0m \\033[3mitalic\\033[0m \\033[4munderline\\033[0m\\n└──────┘\\n'");
    p.term.options.macOptionIsMeta = true;
    copyShortcut(p.term);
    p.term.focus();
    await new Promise(() => {});
  }

  async function withPane(slot, fn) { const p = await pane(slot, 140, 45); try { return await fn(p); } finally { await p.remove(); } }
  const steps = {
    idle,
    echo: () => withPane(cfg.slots[0], (p) => B.echo(p)),
    reattach: () => withPane(cfg.slots[0], async (p) => { await B.fullscreen(p); return reattach(p); }),
    resize: () => withPane(cfg.slots[2], (p) => resize(p)),
    raw,
    manual,
    background,
    flood: () => withPane(cfg.slots[1], (p) => B.flood(p)),
  };
  for (const name of cfg.steps || Object.keys(steps).filter((s) => !['manual', 'background'].includes(s))) {
    try { host.emit({result: {[name]: await steps[name]()}}); } catch (e) { host.emit({result: {[name]: {error: String(e && e.message || e)}}}); }
  }
  host.emit({result: {env: {webgl: glInfo, user_agent: navigator.userAgent, device_pixel_ratio: devicePixelRatio, visible: document.visibilityState}}});
  host.emit({done: true});
})();
