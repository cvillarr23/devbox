// The session view's sidebar widget host. Each widget renders inside the widget-shell (registry
// contract 1) with its own ctx, which records every subscription, poll and cleanup the widget
// makes and undoes them when the widget unmounts, so nothing outlives it.
//
// A widget is registerWidget({id, title, order, component}), rendered as
// <component ctx open setBadge/>, or the older registerWidget({id, title, order, mount}),
// mounted by LegacyWidget. A mount widget may also define refresh(ctx) (the tab is visible again
// or the session reconnected), onCollapse(ctx), onExpand(ctx) and unmount(el, ctx).
import {html, render, Component, Badge, Stack, LegacyWidget, pollScheduler, browserEnv, registry, useState, useEffect, useMemo} from 'devbox/ui';

// A per-widget ctx on top of the page's shared BASE ctx (whose getters stay live).
// widget: the registered widget, for its optional hooks. open: the starting fold state.
// setBadge(badge): receives {text, tone} or null. env: pollScheduler's environment.
// The host drives it with setOpen(open), refresh() and dispose(); widgets use the rest.
// refresh() also reruns running polls at once; refresh({polls: false}) only calls the hook, for
// when the polls refresh themselves (the tab becoming visible).
export function widgetContext(base, {widget = {}, open = true, setBadge = () => {}, env = browserEnv()} = {}) {
  const cleanups = new Set();
  const polls = new Set();
  let disposed = false;
  let isOpen = open;
  const ctx = Object.create(base);

  // Records STOP to run on dispose and returns a function that runs it early, once.
  const track = (stop) => {
    if (disposed) { runQuietly(stop); return () => {}; }
    const once = () => { if (cleanups.delete(once)) runQuietly(stop); };
    cleanups.add(once);
    return once;
  };
  // After dispose the base is never called, since watchWidget may call back or fetch at once.
  // The callback is wrapped per registration: the base keeps callbacks in Sets, so two widgets
  // passing the same function would otherwise share one entry and unsubscribe each other.
  const subscription = (method) => (...args) => {
    if (disposed) return () => {};
    const cb = args.at(-1);
    if (typeof cb === 'function') args[args.length - 1] = (...a) => cb(...a);
    const off = base[method](...args);
    return track(typeof off === 'function' ? off : () => {});
  };
  const hook = (name) => { if (typeof widget[name] === 'function') runQuietly(() => widget[name](ctx)); };

  // Descriptors rather than Object.assign, so `open` stays a getter.
  Object.defineProperties(ctx, Object.getOwnPropertyDescriptors({
    onMetaChange: subscription('onMetaChange'),
    onStatusChange: subscription('onStatusChange'),
    watchWidget: subscription('watchWidget'),
    onDispose(fn) { track(fn); },
    // Runs FN now and every MS while the widget is unfolded and the tab is visible, and at once on
    // unfolding, becoming visible or coming back online. Runs never overlap. Returns stop().
    poll(fn, ms) {
      const p = startablePoll(fn, ms, env);
      polls.add(p);
      if (isOpen && !disposed) p.start();
      return track(() => { p.stop(); polls.delete(p); });
    },
    // Text in the widget header, such as "3 open"; null or '' clears it. tone is a Badge tone.
    setBadge(text, {tone} = {}) {
      if (disposed) return;
      setBadge(text === null || text === undefined || text === '' ? null : {text: String(text), tone});
    },
    // For mount widgets, which don't render through Preact; a component renders from its open prop,
    // since this changes only after the fold has rendered.
    get open() { return isOpen; },
    setOpen(next) {
      if (disposed || next === isOpen) return;
      isOpen = next;
      for (const p of polls) if (isOpen) p.start(); else p.stop();
      hook(isOpen ? 'onExpand' : 'onCollapse');
    },
    refresh({polls: rerun = true} = {}) {
      if (disposed) return;
      if (rerun) for (const p of polls) p.restart();
      hook('refresh');
    },
    // Undoes everything, newest first. Later subscriptions are undone as soon as they are made,
    // so an async mount that finishes after teardown leaks nothing.
    dispose() {
      if (disposed) return;
      disposed = true;
      for (const stop of [...cleanups].reverse()) stop();
    },
  }));
  return ctx;
}

function runQuietly(fn) {
  try { fn(); } catch (e) { console.error(e); }
}

// A poll that can stop and start again, keeping one chain so a run started before a fold
// finishes before the next one starts. Stopping drops the runs still queued behind it.
function startablePoll(fn, ms, env) {
  let chain = Promise.resolve();
  let scheduler = null;
  let generation = 0;
  const run = () => {
    const queued = generation;
    chain = chain.catch(() => {}).then(() => (queued === generation && env.visible() ? fn() : undefined));
    return chain;
  };
  return {
    start() { if (!scheduler) scheduler = pollScheduler(run, ms, env); },
    stop() { if (scheduler) { generation++; scheduler.stop(); scheduler = null; } },
    // Runs now and restarts the interval, if running.
    restart() { if (scheduler) { this.stop(); this.start(); } },
  };
}

// Refreshes CTX when the tab becomes visible again or the session view reconnects its terminal.
function refreshOnReturn(ctx) {
  const visible = () => { if (document.visibilityState === 'visible') ctx.refresh({polls: false}); };
  const reconnected = () => ctx.refresh();
  document.addEventListener('visibilitychange', visible);
  addEventListener('devbox:reconnected', reconnected);
  return () => { document.removeEventListener('visibilitychange', visible); removeEventListener('devbox:reconnected', reconnected); };
}

const badgeNode = (badge) => badge && html`<${Badge} tone=${badge.tone}>${badge.text}<//>`;

// One widget in its shell. The fold state is kept per browser under prefs `closed.<id>`.
export function WidgetSlot({widget, base, prefs, env, onBadge}) {
  const key = 'closed.' + widget.id;
  const [open, setOpen] = useState(() => !prefs.get(key, widget.defaultOpen === false));
  const [badge, setBadgeState] = useState(null);
  const setBadge = (next) => { setBadgeState(next); if (onBadge) onBadge(widget.id, next); };
  const toggle = (next) => { prefs.set(key, !next); setOpen(next); };
  const Shell = registry.get('widget-shell');
  return html`<${Shell} title=${widget.title || widget.id} heading=${2} badge=${badgeNode(badge)} open=${open} onToggle=${toggle}>
    <${WidgetBoundary} key=${widget.id}><${WidgetBody} widget=${widget} base=${base} open=${open} setBadge=${setBadge} env=${env}/><//><//>`;
}

// The widget itself, which owns its ctx: if the shell is swapped (a failing override falls back
// to the default) the body mounts again with a fresh ctx and the old one is disposed with it.
function WidgetBody({widget, base, open, setBadge, env}) {
  const ctx = useMemo(() => widgetContext(base, {widget, open, setBadge, env}), [widget]);
  useEffect(() => () => ctx.dispose(), [ctx]);
  useEffect(() => ctx.setOpen(open), [ctx, open]);
  useEffect(() => refreshOnReturn(ctx), [ctx]);
  const Body = widget.component;
  return Body ? html`<${Body} ctx=${ctx} open=${open} setBadge=${ctx.setBadge}/>` : html`<${LegacyWidget} widget=${widget} ctx=${ctx}/>`;
}

// Keeps a component widget that throws while rendering to its own "Widget failed:" line, so the
// other widgets keep working.
class WidgetBoundary extends Component {
  static getDerivedStateFromError(error) { return {error}; }
  componentDidCatch(error) { console.error(error); this.setState({error}); }
  render({children}, {error}) {
    if (!error) return children;
    return html`<div class="dx-legacy"><div class="widget-error">Widget failed: ${(error && error.message) || String(error)}</div></div>`;
  }
}

// Renders WIDGETS (already in order) into EL. Returns stop(), which unmounts them all.
// onBadge(id, badge) lets the page mirror widget badges elsewhere, such as the phone's Widgets tab.
export function startWidgetHost(el, {widgets, base, prefs, onBadge}) {
  render(html`<${Stack}>${widgets.map((w) => html`<${WidgetSlot} key=${w.id} widget=${w} base=${base} prefs=${prefs} onBadge=${onBadge}/>`)}<//>`, el);
  return () => render(null, el);
}
