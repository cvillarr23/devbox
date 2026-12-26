// The measurements. A classic script, so it can also be injected into the dashboard's own terminal page.
// A "pane" is {term, type(text)}: an xterm.js Terminal and a function that sends keys to its session.
(() => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const CHARS = 'abcdefghijklmnopqrstuvwxyz';

  function percentiles(values) {
    const v = [...values].sort((a, b) => a - b);
    const at = (p) => (v.length ? Math.round(v[Math.min(v.length - 1, Math.floor(v.length * p))] * 10) / 10 : null);
    return {n: v.length, p50: at(.5), p95: at(.95), max: v.length ? Math.round(v[v.length - 1] * 10) / 10 : null};
  }

  // Every line of the visible screen.
  function screen(term) {
    const b = term.buffer.active;
    return Array.from({length: term.rows}, (_, y) => b.getLine(b.viewportY + y)?.translateToString(true) || '');
  }

  // Resolves with the time of the first render after which TEST holds, or null after TIMEOUT.
  function rendered(term, test, timeout) {
    return new Promise((resolve) => {
      const done = (value) => { sub.dispose(); clearTimeout(timer); resolve(value); };
      const sub = term.onRender(() => { if (test()) done(performance.now()); });
      const timer = setTimeout(() => done(null), timeout);
    });
  }

  const cell = (term, x, y) => term.buffer.active.getLine(y)?.getCell(x)?.getChars();

  // The longest gap between animation frames until the returned function is called.
  function watchFrames() {
    let last = performance.now(), worst = 0, on = true;
    const tick = (now) => { worst = Math.max(worst, now - last); last = now; if (on) requestAnimationFrame(tick); };
    requestAnimationFrame(tick);
    return () => { on = false; return Math.round(Math.max(worst, performance.now() - last)); };
  }

  async function run(pane, line, wait = 1200) { pane.type(line + '\r'); await sleep(wait); }

  // The attach has drawn and gone quiet for a second.
  async function settled(term, limit = 30000) {
    const start = performance.now();
    let last = start, seen = false;
    const sub = term.onWriteParsed(() => { last = performance.now(); seen = true; });
    while (performance.now() - start < limit && !(seen && performance.now() - last > 1000)) await sleep(100);
    sub.dispose();
  }

  const cursor = (term) => { const b = term.buffer.active; return {x: b.cursorX, y: b.baseY + b.cursorY}; };

  // Types COUNT keys from START; each one's time runs from the send to the render that shows it in its cell.
  // The cell is counted, not read from the cursor, which is elsewhere while Zellij redraws another pane.
  async function keys(pane, start, count, gap, stop = () => false) {
    const {term} = pane, times = [];
    let {x, y} = start;
    let lost = 0, missed = 0;  // missed: in a row
    for (let i = 0; i < count && missed < 5 && !stop(); i++) {
      if (i % 40 === 39) { pane.type('\r'); x = start.x; y++; await sleep(200); }
      const at = {x: x++, y}, c = CHARS[i % 26];
      const seen = rendered(term, () => cell(term, at.x, at.y) === c, 3000), t0 = performance.now();
      pane.type(c);
      const t1 = await seen;
      if (t1 === null) { lost++; missed++; } else { times.push(t1 - t0); missed = 0; }
      await sleep(gap + (i * 7) % 11);  // off the display's frame rhythm
    }
    return {...percentiles(times), lost};
  }

  // The session's shell pane fills the terminal, once per session: the action is a toggle.
  const full = new Set();
  let asked = 0;
  async function fullscreen(pane) {
    await settled(pane.term);
    if (full.has(pane.slot)) return;
    const shows = (text) => screen(pane.term).some((l) => l.includes(text));
    // Zellij can drop what is typed while a session is still starting, so this types until the shell answers.
    // A new word each time: an earlier step's answer doesn't show that the shell is free now.
    const ready = `READY${++asked}`;
    for (let i = 0; i < 15 && !shows(`KIT-${ready}`); i++) await run(pane, `\x15printf 'KIT-%s\\n' ${ready}`, 2000);
    if (!shows(`KIT-${ready}`)) throw new Error('the shell did not start');
    if (shows('FULLSCREEN')) { full.add(pane.slot); return; }
    // Sent once and then waited for: on a slow server a second toggle would undo the first.
    const filled = rendered(pane.term, () => shows('FULLSCREEN'), 60000);
    await run(pane, 'until zellij action toggle-fullscreen; do sleep .1; done');
    if (await filled === null) throw new Error('the pane did not fill the window');
    full.add(pane.slot);
  }

  async function echo(pane, count = 200) {
    await fullscreen(pane);
    await run(pane, 'clear; cat >/dev/null');
    const result = await keys(pane, cursor(pane.term), count, 35);
    pane.type('\x03');
    return result;
  }

  // Types in one Zellij pane while the pane below prints 50 MB, four times over so there are enough keys to count.
  async function flood(pane, mb = 50) {
    await settled(pane.term);
    const text = 'the quick brown fox jumps over the lazy dog 0123456789 the quick brown fox';
    // Zellij sometimes answers "There is no active session!", so both actions are tried until they work.
    const split = rendered(pane.term, () => screen(pane.term).some((l) => l.includes('KIT-SPLIT')), 30000);
    pane.type(`until zellij action new-pane -d down -- sh -c 'sleep 12; for i in 1 2 3 4; do yes "${text}" | head -c ${mb}000000; done; echo; echo KIT-END; sleep 600'; do sleep .1; done; until zellij action move-focus up; do sleep .1; done; printf 'KIT-%s\\n' SPLIT\r`);
    if (await split === null) throw new Error('Zellij did not split the screen');
    await run(pane, 'clear; cat >/dev/null');
    const start = cursor(pane.term);
    if (start.y > pane.term.rows / 2) throw new Error('the upper pane did not get the focus');
    const ended = () => screen(pane.term).some((l) => l.includes('KIT-END') && !l.includes('sleep'));
    await rendered(pane.term, () => screen(pane.term).some((l) => l.includes('quick brown') && !l.includes('sleep')), 30000);
    const stopFrames = watchFrames(), t0 = performance.now();
    const result = await keys(pane, start, 400, 30, ended);
    return {...result, worst_frame_ms: stopFrames(), seconds: Math.round(performance.now() - t0) / 1000, ended: ended()};
  }

  window.kitBench = {sleep, percentiles, screen, rendered, watchFrames, run, settled, fullscreen, keys, echo, flood};
})();
