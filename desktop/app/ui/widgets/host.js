// The `ctx` that the dashboard's widgets get, for one session in the app. The widgets run unchanged: their
// requests go through the Rust core, and what the sidebar already knows is answered here without one.
import {errorOf} from '../sidebar/action-model.js';

const answer = (status, data) => ({ok: status >= 200 && status < 300, status, data});

/** The dashboard's preferences, under the same keys. */
export const prefsIn = (storage) => ({
  get(key, fallback) {
    try {
      const value = storage().getItem(`devbox.${key}`);
      return value === null ? fallback : JSON.parse(value);
    } catch {
      return fallback;
    }
  },
  set(key, value) {
    try {
      storage().setItem(`devbox.${key}`, JSON.stringify(value));
    } catch (error) {
      console.error('The preference isn’t saved:', error);
    }
  },
});

/** Callbacks for the widget revisions of a session, called once at once and again when one moves. */
function revisionWatches(revisionOf) {
  const watches = new Set();
  const call = (watch) => {
    watch.seen = revisionOf(watch.name);
    try {
      watch.callback(watch.seen);
    } catch (error) {
      console.error(error);
    }
  };
  return {
    add(name, callback) {
      const watch = {name, callback};
      watches.add(watch);
      call(watch);
      return () => watches.delete(watch);
    },
    check() {
      for (const watch of [...watches]) if (revisionOf(watch.name) !== watch.seen) call(watch);
    },
  };
}

/** The notes as last read, which stand while the node's revision says that they haven't changed. */
function notesCache(send, revisionOf) {
  let last = null;
  let writes = 0;
  const read = async () => {
    if (last && last.data.version === revisionOf('notes')) return last;
    const before = writes;
    const result = await send('GET', '/notes');
    // A read that started before a write can hold the text from before it.
    if (result.ok && writes === before) last = result;
    return result;
  };
  const write = async (body) => {
    writes++;
    last = null;
    try {
      return await send('PUT', '/notes', body);
    } finally {
      writes++;
      last = null;
    }
  };
  return {read, write};
}

/** The session's meta, with its listeners. A read that a newer one overtook is dropped. */
function metaOf(first, send) {
  let meta = first || {};
  let reads = 0;
  const listeners = new Set();
  return {
    get: () => ({...meta}),
    async refresh() {
      const mine = ++reads;
      const result = await send('GET', '/meta');
      if (!result.ok) throw new Error(result.data?.error || 'could not read the session');
      result.fresh = mine === reads;
      if (!result.fresh) return result;
      meta = result.data || {};
      for (const listener of [...listeners]) listener({...meta});
      return result;
    },
    onChange(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}

/**
 * SESSION is {gateway, uid}, OPENED what the core answered for it, and NODES the gateway's sessions as the
 * sidebar has them now. Returns {ctx, update(nodes)}; call update when the sidebar's sessions change.
 */
export function panelContext({core, session, opened, nodes, prefs, focusTerminal}) {
  let current = nodes;
  const node = () => current.find((each) => each.uid === session.uid);
  const revisionOf = (widget) => node()?.widget_revs?.[widget] ?? 0;
  const send = async (method, path, body) => {
    const result = await core.request(opened.panel, method, path, body).catch((problem) => {
      throw errorOf(problem);
    });
    return answer(result.status, result.data);
  };
  const watches = revisionWatches(revisionOf);
  const notes = notesCache(send, revisionOf);
  const meta = metaOf(opened.meta, send);
  const tree = () => answer(200, {nodes: Object.fromEntries(current.map((each) => [each.name, each]))});

  const ctx = {
    /** For what is kept in the preferences: a uid, because a name can pass to another session. */
    scope: `${session.gateway}/${session.uid}`,
    get session() {
      return node()?.name ?? '';
    },
    get meta() {
      return meta.get();
    },
    refreshMeta: meta.refresh,
    onMetaChange: meta.onChange,
    async api(path, {method = 'GET', body} = {}) {
      if (method === 'GET' && path.split('?')[0] === '/tree') return tree();
      if (path !== '/notes') return send(method, path, body);
      return method === 'GET' ? notes.read() : notes.write(body);
    },
    watchWidget: watches.add,
    prefs,
    focusTerminal,
  };
  return {
    ctx,
    update(next) {
      current = next;
      watches.check();
    },
  };
}
