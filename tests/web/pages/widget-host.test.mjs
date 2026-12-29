import {test} from 'node:test';
import assert from 'node:assert/strict';
import {pathToFileURL} from 'node:url';
import {WEB, ui, vendor} from '../ui/_load.mjs';

const {widgetContext, WidgetSlot, WidgetHost} = await import(pathToFileURL(WEB + 'pages/widget-host.js').href);
const {html} = await ui('base/html.js');
const {renderToString} = await vendor('preact/render-to-string.module.js');

// A fake clock and visibility, as in use-poll.test.mjs: timers run only when flush() is called.
function fakeEnv() {
  const timers = new Map();
  let id = 0,
    visible = true;
  const onVis = new Set();
  return {
    timers,
    setTimeout(f) {
      timers.set(++id, f);
      return id;
    },
    clearTimeout(t) {
      timers.delete(t);
    },
    visible: () => visible,
    onVisibility(cb) {
      onVis.add(cb);
      return () => onVis.delete(cb);
    },
    async flush() {
      const fs = [...timers.values()];
      timers.clear();
      for (const f of fs) await f();
    },
    setVisible(v) {
      visible = v;
      for (const cb of [...onVis]) cb();
    },
    get listeners() {
      return onVis.size;
    },
  };
}

const settle = () => new Promise((r) => setImmediate(r));

// The page's shared ctx: each subscription method records its callback and returns an unsubscribe.
function fakeBase() {
  const subs = {onMetaChange: new Set(), onStatusChange: new Set(), watchWidget: new Set()};
  const sub =
    (kind) =>
    (...args) => {
      const cb = args.at(-1);
      subs[kind].add(cb);
      return () => subs[kind].delete(cb);
    };
  return {
    subs,
    session: 'ui-1',
    get meta() {
      return {title: 'live'};
    },
    onMetaChange: sub('onMetaChange'),
    onStatusChange: sub('onStatusChange'),
    watchWidget: sub('watchWidget'),
  };
}

const counts = (base) => Object.fromEntries(Object.entries(base.subs).map(([k, s]) => [k, s.size]));

test('the widget ctx keeps the base ctx and its live getters', () => {
  const ctx = widgetContext(fakeBase(), {env: fakeEnv()});
  assert.equal(ctx.session, 'ui-1');
  assert.deepEqual(ctx.meta, {title: 'live'});
});

test('every subscription is undone on dispose', () => {
  const base = fakeBase();
  const ctx = widgetContext(base, {env: fakeEnv()});
  ctx.onMetaChange(() => {});
  ctx.onStatusChange(() => {});
  ctx.watchWidget('needs', () => {});
  assert.deepEqual(counts(base), {onMetaChange: 1, onStatusChange: 1, watchWidget: 1});
  ctx.dispose();
  assert.deepEqual(counts(base), {onMetaChange: 0, onStatusChange: 0, watchWidget: 0});
});

test('an unsubscribe a widget calls itself runs once, and not again on dispose', () => {
  let stops = 0;
  const base = {
    watchWidget: () => () => {
      stops++;
    },
  };
  const ctx = widgetContext(base, {env: fakeEnv()});
  const off = ctx.watchWidget('needs', () => {});
  off();
  off();
  ctx.dispose();
  assert.equal(stops, 1);
});

test('two widgets subscribing with the same function keep separate subscriptions', () => {
  const base = fakeBase();
  const a = widgetContext(base, {env: fakeEnv()});
  const b = widgetContext(base, {env: fakeEnv()});
  const shared = () => {};
  a.onStatusChange(shared);
  b.onStatusChange(shared);
  assert.equal(base.subs.onStatusChange.size, 2);
  a.dispose();
  assert.equal(base.subs.onStatusChange.size, 1);
  let got = null;
  b.watchWidget('needs', (rev) => {
    got = rev;
  });
  [...base.subs.watchWidget][0](7);
  assert.equal(got, 7);
});

test('onDispose cleanups run once, newest first, and a throwing one does not stop the rest', () => {
  const ran = [];
  const ctx = widgetContext(fakeBase(), {env: fakeEnv()});
  const error = console.error;
  console.error = () => {};
  try {
    ctx.onDispose(() => ran.push('first'));
    ctx.onDispose(() => {
      throw new Error('boom');
    });
    ctx.onDispose(() => ran.push('last'));
    ctx.dispose();
    ctx.dispose();
  } finally {
    console.error = error;
  }
  assert.deepEqual(ran, ['last', 'first']);
});

test('a subscription made after dispose never reaches the base, and a late cleanup runs at once', () => {
  const base = fakeBase();
  let calls = 0;
  base.watchWidget = () => {
    calls++;
    return () => {};
  };
  const ctx = widgetContext(base, {env: fakeEnv()});
  ctx.dispose();
  ctx.watchWidget('needs', () => {});
  assert.equal(calls, 0);
  ctx.onStatusChange(() => {});
  let ran = false;
  ctx.onDispose(() => {
    ran = true;
  });
  assert.equal(base.subs.onStatusChange.size, 0);
  assert.equal(ran, true);
});

test('poll runs now and once per interval, and dispose leaves no timer or listener', async () => {
  const env = fakeEnv();
  const ctx = widgetContext(fakeBase(), {env});
  let n = 0;
  ctx.poll(() => {
    n++;
  }, 1000);
  await settle();
  assert.equal(n, 1);
  await env.flush();
  assert.equal(n, 2);
  ctx.dispose();
  assert.equal(env.timers.size, 0);
  assert.equal(env.listeners, 0);
});

test('folding stops polling and unfolding polls at once', async () => {
  const env = fakeEnv();
  const ctx = widgetContext(fakeBase(), {env});
  let n = 0;
  ctx.poll(() => {
    n++;
  }, 1000);
  await settle();
  ctx.setOpen(false);
  assert.equal(ctx.open, false);
  assert.equal(env.timers.size, 0);
  assert.equal(env.listeners, 0);
  await env.flush();
  assert.equal(n, 1);
  ctx.setOpen(true);
  await settle();
  assert.equal(n, 2);
  assert.equal(env.timers.size, 1);
});

test('a widget that starts folded does not poll until unfolded', async () => {
  const env = fakeEnv();
  const ctx = widgetContext(fakeBase(), {env, open: false});
  let n = 0;
  ctx.poll(() => {
    n++;
  }, 1000);
  await settle();
  assert.equal(n, 0);
  assert.equal(env.timers.size, 0);
  ctx.setOpen(true);
  await settle();
  assert.equal(n, 1);
});

test('a hidden tab leaves no timer, and becoming visible polls at once', async () => {
  const env = fakeEnv();
  const ctx = widgetContext(fakeBase(), {env});
  let n = 0;
  ctx.poll(() => {
    n++;
  }, 1000);
  await settle();
  env.setVisible(false);
  assert.equal(env.timers.size, 0);
  env.setVisible(true);
  await settle();
  assert.equal(n, 2);
  ctx.dispose();
});

test('fold and unfold cycles never add timers', async () => {
  const env = fakeEnv();
  const ctx = widgetContext(fakeBase(), {env});
  ctx.poll(() => {}, 1000);
  for (let i = 0; i < 5; i++) {
    ctx.setOpen(false);
    ctx.setOpen(true);
    await settle();
  }
  assert.equal(env.timers.size, 1);
  assert.equal(env.listeners, 1);
});

test('a stopped poll stays stopped across unfolding', async () => {
  const env = fakeEnv();
  const ctx = widgetContext(fakeBase(), {env});
  let n = 0;
  const stop = ctx.poll(() => {
    n++;
  }, 1000);
  await settle();
  stop();
  ctx.setOpen(false);
  ctx.setOpen(true);
  await settle();
  assert.equal(n, 1);
  assert.equal(env.timers.size, 0);
});

test('setOpen calls onCollapse and onExpand, and refresh calls refresh, with the widget ctx', () => {
  const calls = [];
  const widget = {
    onCollapse: (c) => calls.push(['collapse', c]),
    onExpand: (c) => calls.push(['expand', c]),
    refresh: (c) => calls.push(['refresh', c]),
  };
  const ctx = widgetContext(fakeBase(), {widget, env: fakeEnv()});
  ctx.setOpen(true); // already open: no call
  ctx.setOpen(false);
  ctx.setOpen(true);
  ctx.refresh();
  ctx.dispose();
  ctx.refresh();
  ctx.setOpen(false);
  assert.deepEqual(
    calls.map(([k]) => k),
    ['collapse', 'expand', 'refresh'],
  );
  assert.ok(calls.every(([, c]) => c === ctx));
});

test('setBadge sends text and tone to the host, clears on empty, and stops after dispose', () => {
  const seen = [];
  const ctx = widgetContext(fakeBase(), {env: fakeEnv(), setBadge: (b) => seen.push(b)});
  ctx.setBadge('3 open', {tone: 'waiting'});
  ctx.setBadge(2);
  ctx.setBadge('');
  ctx.setBadge(null);
  ctx.dispose();
  ctx.setBadge('late');
  assert.deepEqual(seen, [{text: '3 open', tone: 'waiting'}, {text: '2', tone: undefined}, null, null]);
});

test('refresh reruns running polls at once, but not folded ones or with polls: false', async () => {
  const env = fakeEnv();
  const ctx = widgetContext(fakeBase(), {env});
  let n = 0;
  ctx.poll(() => {
    n++;
  }, 1000);
  await settle();
  ctx.refresh();
  await settle();
  assert.equal(n, 2);
  assert.equal(env.timers.size, 1);
  ctx.refresh({polls: false});
  await settle();
  assert.equal(n, 2);
  ctx.setOpen(false);
  ctx.refresh();
  await settle();
  assert.equal(n, 2);
  assert.equal(env.timers.size, 0);
});

test('a run queued behind one in flight is dropped when the widget folds', async () => {
  const env = fakeEnv();
  const ctx = widgetContext(fakeBase(), {env});
  let n = 0,
    release;
  ctx.poll(() => {
    n++;
    return new Promise((r) => {
      release = r;
    });
  }, 1000);
  await settle();
  assert.equal(n, 1);
  ctx.refresh(); // queues a second run behind the first
  ctx.setOpen(false);
  release();
  await settle();
  await settle();
  assert.equal(n, 1);
});

test('a slot renders the widget in the shell, folded when its layout says so', () => {
  const Hello = ({ctx, open}) => html`
    <p>hello ${ctx.session} ${String(open)}</p>
  `;
  const widget = {id: 'hello', title: 'Hello', component: Hello};
  const out = renderToString(html`
    <${WidgetSlot} widget=${widget} base=${fakeBase()} closed=${true} env=${fakeEnv()} />
  `);
  assert.match(out, /dx-section closed/);
  assert.match(out, /<span>Hello<\/span>/);
  assert.match(out, /hello ui-1 false/);
});

test('a slot renders a mount widget through the legacy adapter, titled by its id when untitled', () => {
  const widget = {id: 'old', mount() {}};
  const out = renderToString(html`
    <${WidgetSlot} widget=${widget} base=${fakeBase()} env=${fakeEnv()} />
  `);
  assert.match(out, /dx-section"/);
  assert.match(out, /<span>old<\/span>/);
  assert.match(out, /dx-legacy/);
});

test('a component widget that throws shows its own failure line inside the shell', () => {
  const error = console.error;
  console.error = () => {};
  let out;
  try {
    const Broken = () => {
      throw new Error('render nope');
    };
    out = renderToString(html`
      <div>
        ${[
          {id: 'bad', title: 'Bad', component: Broken},
          {
            id: 'ok',
            title: 'Fine',
            component: () => html`
              <p>still here</p>
            `,
          },
        ].map(
          (w) => html`
            <${WidgetSlot} key=${w.id} widget=${w} base=${fakeBase()} env=${fakeEnv()} />
          `,
        )}
      </div>
    `);
  } finally {
    console.error = error;
  }
  assert.match(out, /Widget failed: render nope/);
  assert.match(out, /still here/);
});

test('the slot titles its shell as a level-2 heading', () => {
  const out = renderToString(html`
    <${WidgetSlot} widget=${{id: 'h', title: 'Heads', mount() {}}} base=${fakeBase()} env=${fakeEnv()} />
  `);
  assert.match(out, /<h2 class="hl"><button[^>]*class="tg"/);
});

test('the host renders the saved layout: its order, without hidden widgets, with its folds', () => {
  const widget = (id) => ({
    id,
    title: id,
    component: () => html`
      <p>body ${id}</p>
    `,
  });
  const base = {
    ...fakeBase(),
    meta: {layout: {order: ['b', 'a', 'c'], hidden: ['c'], closed: {a: true}}},
    onMetaChange: () => () => {},
    setMeta: async () => ({}),
  };
  const out = renderToString(html`
    <${WidgetHost} widgets=${[widget('a'), widget('b'), widget('c')]} base=${base} env=${fakeEnv()} level="worker" />
  `);
  assert.deepEqual(
    [...out.matchAll(/<span>(\w)<\/span>/g)].map((m) => m[1]),
    ['b', 'a'],
  );
  assert.equal((out.match(/dx-section closed/g) || []).length, 1);
  assert.doesNotMatch(out, /body c/);
});

test('the needs list shows no add form until its first read has finished', async () => {
  const {NeedsList} = await ui('widgets/needs/needs.js');
  const out = (rows) =>
    renderToString(html`
      <${NeedsList} rows=${rows} onAdd=${async () => true} />
    `);
  assert.doesNotMatch(out(null), /New item/);
  assert.match(out([]), /Nothing needs you right now/);
  assert.doesNotMatch(out([]), /New item/);
});
