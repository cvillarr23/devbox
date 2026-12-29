// The session page's panes: rail | terminal | widgets. Picks the layout from the window width,
// applies the widths in effect, and runs the splitters, the folds, the rail's peek and the widgets
// drawer. Sizes and folds are per browser (prefs). The terminal's box changes only with a layout,
// a fold, a drag or the window; the peek and the drawer lie over it, so zellij is not resized.
import {mount as mountSplitter} from '../ui/containers/splitter.js';
import {devboxTelemetry} from '../ui/app/telemetry.js';
import {
  layoutOf,
  readPrefs,
  paneWidths,
  dragWidth,
  keyStep,
  railDots,
  RAIL,
  SIDE,
  DOTS_W,
  WIDE_MIN,
  DOTS_MIN,
  PHONE_MAX,
} from '../ui/session/pane-layout-model.js';

// els: {app, rail, sidebar, railSplit, sideSplit, widgetsBtn, closeBtn, openBtn}; onFocusTerminal()
// after a fold, as the old sidebar toggle did.
export function startPanes({prefs, els, onFocusTerminal}) {
  const stored = readPrefs(prefs);
  const st = {layout: layoutOf(innerWidth), hasRail: false, peek: false, drawer: false, widths: {rail: 0, side: 0}};

  function apply() {
    els.app.dataset.layout = st.layout;
    const dots = st.hasRail && railDots(st.layout, stored.railFolded);
    st.widths = paneWidths({
      viewport: els.app.clientWidth || innerWidth,
      layout: st.layout,
      hasRail: st.hasRail,
      ...stored,
    });
    const root = document.documentElement.style;
    root.setProperty('--rail-w', st.widths.rail + 'px');
    root.setProperty('--sidebar-w', (st.widths.side || stored.side) + 'px');
    root.setProperty('--rail-peek-w', Math.min(stored.rail, Math.max(DOTS_W, innerWidth - 2 * DOTS_W)) + 'px');
    els.rail.classList.toggle('dots', dots && !st.peek);
    els.rail.classList.toggle('peek', dots && st.peek);
    document.body.classList.toggle('collapsed', stored.sideFolded && st.layout !== 'drawer');
    els.sidebar.classList.toggle('open', st.layout === 'drawer' && st.drawer);
    els.widgetsBtn.hidden = st.layout !== 'drawer';
    els.widgetsBtn.setAttribute('aria-expanded', String(st.layout === 'drawer' && st.drawer));
    drawSplitters(dots);
  }

  function drawSplitters(dots) {
    els.railSplit.hidden = !st.hasRail || dots || st.layout === 'phone';
    els.sideSplit.hidden = stored.sideFolded || st.layout === 'drawer' || st.layout === 'phone';
    if (!els.railSplit.hidden) mountSplitter(els.railSplit, splitterProps('rail', 'ws-rail', 'Resize rail'));
    if (!els.sideSplit.hidden) mountSplitter(els.sideSplit, splitterProps('side', 'sidebar', 'Resize widgets'));
  }

  function splitterProps(kind, controls, label) {
    const b = kind === 'rail' ? RAIL : SIDE;
    return {
      label,
      controls,
      value: st.widths[kind],
      min: b.min,
      max: b.max,
      onDrag: (x) =>
        resize(
          kind,
          dragWidth(
            kind,
            x - els.app.getBoundingClientRect().left,
            els.app.clientWidth,
            st.widths[kind === 'rail' ? 'side' : 'rail'],
          ),
        ),
      onKey: (key) => {
        const w = keyStep(kind, st.widths[kind], key);
        if (w === null) return false;
        resize(kind, w);
        return true;
      },
      onCommit: (how) => {
        prefs.set(kind === 'rail' ? 'railWidth' : 'width', stored[kind]);
        if (how === 'drag') onFocusTerminal();
      },
      onReset: () => {
        resize(kind, b.def);
        prefs.set(kind === 'rail' ? 'railWidth' : 'width', b.def);
      },
    };
  }

  function resize(kind, width) {
    stored[kind] = width;
    apply();
  }

  function setLayout() {
    const next = layoutOf(innerWidth);
    if (next !== st.layout) {
      st.layout = next;
      st.peek = false;
      if (next !== 'drawer') st.drawer = false;
      apply();
      dispatchEvent(new Event('devbox:layout'));
    } else apply(); // same layout, new width: the stored widths may give way or come back
  }

  function setSideFolded(folded) {
    stored.sideFolded = folded;
    prefs.set('collapsed', folded);
    apply();
    onFocusTerminal();
  }

  function setDrawer(open, {focus = true} = {}) {
    st.drawer = open;
    apply();
    if (!focus) return;
    if (open) els.closeBtn.focus();
    else els.widgetsBtn.focus();
  }

  // At wide the rail folds and unfolds for good; below it the dots open the full rail over the terminal.
  function toggleRail() {
    devboxTelemetry.feature('pm_rail');
    if (st.layout === 'wide' && !st.peek) {
      stored.railFolded = !stored.railFolded;
      prefs.set('railFolded', stored.railFolded);
      apply();
      dispatchEvent(new Event('devbox:layout'));
      onFocusTerminal();
    } else setPeek(!st.peek);
  }

  function setPeek(on) {
    if (st.peek === on) return;
    st.peek = on;
    apply();
    dispatchEvent(new Event('devbox:layout'));
  }

  // Escape closes the drawer, then the peek. Keys typed in a terminal frame never reach this document.
  function onKey(e) {
    if (e.key !== 'Escape' || e.defaultPrevented) return;
    if (st.layout === 'drawer' && st.drawer) {
      e.preventDefault();
      setDrawer(false);
    } else if (st.peek) {
      e.preventDefault();
      setPeek(false);
    }
  }

  els.closeBtn.onclick = () => (st.layout === 'drawer' ? setDrawer(false) : setSideFolded(true));
  els.openBtn.onclick = () => setSideFolded(false);
  els.widgetsBtn.onclick = () => setDrawer(!st.drawer);
  document.addEventListener('keydown', onKey);
  for (const q of [`(min-width:${WIDE_MIN}px)`, `(min-width:${DOTS_MIN}px)`, `(max-width:${PHONE_MAX}px)`])
    matchMedia(q).addEventListener('change', setLayout);
  addEventListener('resize', setLayout);
  apply();

  return {
    get layout() {
      return st.layout;
    },
    // How the rail draws: dots (folded, or below wide) unless it is peeking; peek: laid over the terminal.
    railView: () => ({
      dots: st.hasRail && railDots(st.layout, stored.railFolded) && !st.peek,
      peek: st.peek,
      wide: st.layout === 'wide',
    }),
    toggleRail,
    closePeek: () => setPeek(false),
    setHasRail(on) {
      st.hasRail = on;
      apply();
      dispatchEvent(new Event('devbox:layout'));
    },
  };
}
