// The session view's sidebar widget host. Each widget renders inside the widget-shell (registry
// contract 1) with its own ctx, which records every subscription, poll and cleanup the widget
// makes and undoes them when the widget unmounts, so nothing outlives it.
//
// A widget is registerWidget({id, title, order, component}), rendered as
// <component ctx open setBadge/>, or the older registerWidget({id, title, order, mount}),
// mounted by LegacyWidget. A mount widget may also define refresh(ctx) (the tab is visible again
// or the session reconnected), onCollapse(ctx), onExpand(ctx) and unmount(el, ctx).
import {
  html,
  render,
  Component,
  Badge,
  Stack,
  LegacyWidget,
  Menu,
  Empty,
  Button,
  pollScheduler,
  browserEnv,
  registry,
  useState,
  useEffect,
  useMemo,
  useRef,
} from 'devbox/ui';
import {devboxTelemetry} from '../ui/app/telemetry.js';
import {
  resolveLayout,
  overrideOf,
  saveLayout,
  failedSave,
  retryOf,
  withFold,
  withHidden,
  moved,
} from '../ui/session/layout-model.js';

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
    if (disposed) {
      runQuietly(stop);
      return () => {};
    }
    const once = () => {
      if (cleanups.delete(once)) runQuietly(stop);
    };
    cleanups.add(once);
    return once;
  };
  // After dispose the base is never called, since watchWidget may call back or fetch at once.
  // The callback is wrapped per registration: the base keeps callbacks in Sets, so two widgets
  // passing the same function would otherwise share one entry and unsubscribe each other.
  const subscription =
    (method) =>
    (...args) => {
      if (disposed) return () => {};
      const cb = args.at(-1);
      if (typeof cb === 'function') args[args.length - 1] = (...a) => cb(...a);
      const off = base[method](...args);
      return track(typeof off === 'function' ? off : () => {});
    };
  const hook = (name) => {
    if (typeof widget[name] === 'function') runQuietly(() => widget[name](ctx));
  };

  // Descriptors rather than Object.assign, so `open` stays a getter.
  Object.defineProperties(
    ctx,
    Object.getOwnPropertyDescriptors({
      onMetaChange: subscription('onMetaChange'),
      onStatusChange: subscription('onStatusChange'),
      watchWidget: subscription('watchWidget'),
      onDispose(fn) {
        track(fn);
      },
      // Runs FN now and every MS while the widget is unfolded and the tab is visible, and at once on
      // unfolding, becoming visible or coming back online. Runs never overlap. Returns stop().
      poll(fn, ms) {
        const p = startablePoll(fn, ms, env);
        polls.add(p);
        if (isOpen && !disposed) p.start();
        return track(() => {
          p.stop();
          polls.delete(p);
        });
      },
      // Text in the widget header, such as "3 open"; null or '' clears it. tone is a Badge tone.
      setBadge(text, {tone} = {}) {
        if (disposed) return;
        setBadge(text === null || text === undefined || text === '' ? null : {text: String(text), tone});
      },
      // For mount widgets, which don't render through Preact; a component renders from its open prop,
      // since this changes only after the fold has rendered.
      get open() {
        return isOpen;
      },
      setOpen(next) {
        if (disposed || next === isOpen) return;
        isOpen = next;
        for (const p of polls)
          if (isOpen) p.start();
          else p.stop();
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
    }),
  );
  return ctx;
}

function runQuietly(fn) {
  try {
    fn();
  } catch (e) {
    console.error(e);
  }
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
    start() {
      if (!scheduler) scheduler = pollScheduler(run, ms, env);
    },
    stop() {
      if (scheduler) {
        generation++;
        scheduler.stop();
        scheduler = null;
      }
    },
    // Runs now and restarts the interval, if running.
    restart() {
      if (scheduler) {
        this.stop();
        this.start();
      }
    },
  };
}

// Refreshes CTX when the tab becomes visible again or the session view reconnects its terminal.
function refreshOnReturn(ctx) {
  const visible = () => {
    if (document.visibilityState === 'visible') ctx.refresh({polls: false});
  };
  const reconnected = () => ctx.refresh();
  document.addEventListener('visibilitychange', visible);
  addEventListener('devbox:reconnected', reconnected);
  return () => {
    document.removeEventListener('visibilitychange', visible);
    removeEventListener('devbox:reconnected', reconnected);
  };
}

const badgeNode = (badge) =>
  badge &&
  html`
    <${Badge} tone=${badge.tone}>${badge.text}<//>
  `;

// One widget in its shell. Its fold state comes from the session's layout, which the host saves.
export function WidgetSlot({widget, base, closed, onFold, env, onBadge}) {
  const [badge, setBadgeState] = useState(null);
  const setBadge = (next) => {
    setBadgeState(next);
    if (onBadge) onBadge(widget.id, next);
  };
  // A hidden widget leaves no count behind in what mirrors its badge.
  useEffect(
    () => () => {
      if (onBadge) onBadge(widget.id, null);
    },
    [],
  );
  const Shell = registry.get('widget-shell');
  return html`
    <${Shell}
      title=${widget.title || widget.id}
      heading=${2}
      badge=${badgeNode(badge)}
      open=${!closed}
      onToggle=${(next) => {
        if (next) devboxTelemetry.feature('widget_' + widget.id);
        onFold(widget.id, !next);
      }}
    >
      <${WidgetBoundary} key=${widget.id}>
        <${WidgetBody} widget=${widget} base=${base} open=${!closed} setBadge=${setBadge} env=${env} />
      <//>
    <//>
  `;
}

// The widget itself, which owns its ctx: if the shell is swapped (a failing override falls back
// to the default) the body mounts again with a fresh ctx and the old one is disposed with it.
function WidgetBody({widget, base, open, setBadge, env}) {
  const ctx = useMemo(() => widgetContext(base, {widget, open, setBadge, env}), [widget]);
  useEffect(() => () => ctx.dispose(), [ctx]);
  useEffect(() => ctx.setOpen(open), [ctx, open]);
  useEffect(() => refreshOnReturn(ctx), [ctx]);
  const Body = widget.component;
  return Body
    ? html`
        <${Body} ctx=${ctx} open=${open} setBadge=${ctx.setBadge} />
      `
    : html`
        <${LegacyWidget} widget=${widget} ctx=${ctx} />
      `;
}

// Keeps a component widget that throws while rendering to its own "Widget failed:" line, so the
// other widgets keep working.
class WidgetBoundary extends Component {
  static getDerivedStateFromError(error) {
    return {error};
  }
  componentDidCatch(error) {
    console.error(error);
    this.setState({error});
  }
  render({children}, {error}) {
    if (!error) return children;
    return html`
      <div class="dx-legacy">
        <div class="widget-error">Widget failed: ${(error && error.message) || String(error)}</div>
      </div>
    `;
  }
}

// The menu items for ROWS: show or hide each widget, move it, or go back to the defaults.
function layoutItems(rows) {
  const per = rows.flatMap((r, i) => {
    const title = r.widget.title || r.widget.id;
    return [
      {id: 'toggle:' + r.widget.id, label: (r.hidden ? 'Show ' : 'Hide ') + title},
      ...(i > 0 ? [{id: 'up:' + r.widget.id, label: 'Move ' + title + ' up'}] : []),
      ...(i < rows.length - 1 ? [{id: 'down:' + r.widget.id, label: 'Move ' + title + ' down'}] : []),
    ];
  });
  return [
    ...per,
    '-',
    {id: 'reset', label: 'Reset to default layout'},
    {id: 'save-default', label: 'Save as my default layout'},
    {id: 'reset-default', label: 'Reset my default'},
  ];
}

// The layout in effect: the saved override on the session's meta, resolved against the level's
// defaults. Edits show at once and save the whole override; a save that fails puts the saved layout
// back and says so, and a response that a newer save overtook is dropped.
function useLayout(widgets, base, level, mine, ready) {
  const [override, setOverride] = useState(() => (base.meta || {}).layout || {});
  const [failed, setFailed] = useState(null); // {text, next}: the save that failed, for Retry
  const confirmed = useRef(override); // the last layout the server accepted: what a failed save returns to
  const saving = useRef(0);
  const queue = useRef(Promise.resolve());
  useEffect(
    () =>
      base.onMetaChange((m) => {
        confirmed.current = m.layout || {};
        if (!saving.current) setOverride(confirmed.current);
      }),
    [],
  );
  const rows = useMemo(() => resolveLayout(widgets, level, override, mine), [widgets, level, override, mine]);
  // Saves run one after another, so the newest edit is the last one the server stores. Each reads the
  // stored layout first and applies its change to that, so a change made on another device (which a
  // folded widget's poll would not have shown) isn't undone. A failure returns to the confirmed
  // layout, unless a newer edit is still waiting to be saved.
  const save = (change, literal, attempt) => {
    if (!ready) return; // an edit now would be built without the saved default
    setOverride(literal || (attempt && attempt.next) || overrideOf(change(rows)));
    setFailed(null);
    saving.current++;
    queue.current = queue.current.then(async () => {
      try {
        const next = await saveLayout({
          change,
          literal,
          attempt,
          widgets,
          level,
          mine,
          refresh: () => base.refreshMeta(),
          stored: () => (base.meta || {}).layout,
          write: (layout) => base.setMeta({layout}),
        });
        confirmed.current = next;
        if (saving.current === 1) setOverride(next); // the last save shows what the server holds, even after an earlier one failed
      } catch (e) {
        if (saving.current === 1) {
          setOverride(confirmed.current);
          setFailed(failedSave(e, {change, literal}));
        }
      } finally {
        saving.current--;
      }
    });
  };
  const edit = (change) => save(change);
  const fold = (id, closed) => edit((r) => withFold(r, id, closed));
  const pick = (action) => {
    const [verb, id] = action.split(':');
    if (verb === 'reset') save(null, {});
    else if (verb === 'toggle') {
      const hide = !rows.find((x) => x.widget.id === id).hidden;
      edit((r) => withHidden(r, id, hide));
    } else edit((r) => moved(r, id, verb === 'up' ? -1 : 1));
  };
  return {
    rows,
    failed,
    fold,
    pick,
    retry: () =>
      failed && failed.retryable && (({change, literal, attempt}) => save(change, literal, attempt))(retryOf(failed)),
  };
}

// The gateway's settings route, which holds the user's default layout (`widgets.layout`, one entry
// per level) so it follows them across devices.
async function settingsCall(method, body) {
  const res = await fetch('/api/settings', {
    method,
    headers: body ? {'Content-Type': 'application/json'} : {},
    body: body && JSON.stringify(body),
  });
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new Error((data && data.error) || 'could not reach the gateway');
  return (data && data.hidden && data.hidden['widgets.layout']) || {};
}

// The user's default layout for LEVEL, loaded once, and save() / clear() to change it from the
// session's current ROWS. Calls run one after another, so the stored value follows the order of
// the actions; only the newest one's result is shown. A failure leaves the last default in place
// and is shown with a Retry. `ready` is true once a load has succeeded, since an edit made before
// then would be built without the saved default.
function useUserDefault(level) {
  const [layouts, setLayouts] = useState({});
  const [ready, setReady] = useState(false);
  const [failed, setFailed] = useState(null); // {text, run}
  const ticket = useRef(0);
  const queue = useRef(Promise.resolve());
  const run = (call, what) => {
    const mine = ++ticket.current;
    setFailed(null);
    queue.current = queue.current.then(call).then(
      (next) => {
        if (mine === ticket.current) {
          setLayouts(next);
          setReady(true);
        }
      },
      (e) => {
        if (mine === ticket.current)
          setFailed({text: 'Could not ' + what + ': ' + ((e && e.message) || e), run: () => run(call, what)});
      },
    );
  };
  useEffect(() => {
    run(() => settingsCall('GET'), 'load your default layout');
    return () => {
      ticket.current++;
    };
  }, []);
  const change = (value) =>
    run(() => settingsCall('PATCH', {'widgets.layout': {[level]: value}}), 'save your default layout');
  return {mine: layouts[level], ready, failed, save: (rows) => change(overrideOf(rows)), clear: () => change(null)};
}

export function WidgetHost({widgets, base, env, onBadge, level}) {
  const user = useUserDefault(level);
  const layout = useLayout(widgets, base, level, user.mine, user.ready);
  const pick = (action) => {
    if (action === 'save-default') user.save(layout.rows);
    else if (action === 'reset-default') user.clear();
    else layout.pick(action);
  };
  const retryButton = (onClick) => html`
    <${Button} size="sm" onClick=${onClick}>Retry<//>
  `;
  return html`
    <${Stack}>
      <div class="widget-layout-bar">
        <${Menu} label="Widget layout" items=${layoutItems(layout.rows)} onPick=${pick} />
      </div>
      ${
        layout.failed &&
        html`
          <div role="alert">
            <${Empty} err title=${layout.failed.text} action=${layout.failed.retryable && retryButton(layout.retry)} />
          </div>
        `
      }
      ${
        user.failed &&
        html`
          <div role="alert"><${Empty} err title=${user.failed.text} action=${retryButton(user.failed.run)} /></div>
        `
      }
      ${layout.rows
        .filter((r) => !r.hidden)
        .map(
          (r) => html`
            <${WidgetSlot}
              key=${r.widget.id}
              widget=${r.widget}
              base=${base}
              closed=${r.closed}
              onFold=${layout.fold}
              env=${env}
              onBadge=${onBadge}
            />
          `,
        )}
    <//>
  `;
}

// Renders WIDGETS into EL, in the session's saved layout. Returns stop(), which unmounts them all;
// stop.setLevel('pm' | 'worker') switches the defaults once the session turns out to be a PM.
// onBadge(id, badge) lets the page mirror widget badges elsewhere, such as the phone's Widgets tab.
export function startWidgetHost(el, {widgets, base, onBadge, env, level = 'worker'}) {
  const paint = (lvl) =>
    render(
      html`
        <${WidgetHost} widgets=${widgets} base=${base} env=${env} onBadge=${onBadge} level=${lvl} />
      `,
      el,
    );
  paint(level);
  const stop = () => render(null, el);
  stop.setLevel = paint;
  return stop;
}
