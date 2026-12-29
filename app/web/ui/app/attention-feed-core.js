// One connection to the gateway-wide stream, shared by the shared worker and the in-page fallback. It
// tells LISTEN({count}) whenever the needs-you count changes and LISTEN({event}) for each `attention`
// event. A stream the gateway refuses (too many open streams) or that keeps failing falls back to
// polling GET /api/sessions for the count; events need the stream, so the poll retries it now and then.
import {reduce, count, countList} from './attention-feed-model.js';

const POLL_MS = 15000;
const RETRY_STREAM_MS = 120000;

export function createFeed(listen, env = globalThis) {
  let state = null;
  let last = -1;
  let source = null;
  let poller = null;
  let retry = null;
  const tell = (n) => {
    if (n !== last) {
      last = n;
      listen({count: n});
    }
  };

  function poll() {
    env
      .fetch('/api/sessions')
      .then((r) => (r.ok ? r.json() : null))
      .then((list) => {
        if (list) tell(countList(list));
      })
      .catch(() => {});
  }

  function fallBack() {
    if (source) {
      source.close();
      source = null;
    }
    if (!poller) {
      poll();
      poller = env.setInterval(poll, POLL_MS);
    }
    if (!retry)
      retry = env.setTimeout(() => {
        retry = null;
        connect();
      }, RETRY_STREAM_MS);
  }

  function connect() {
    source = new env.EventSource('/api/events');
    const fold = (kind) => (e) => {
      state = reduce(state, kind, JSON.parse(e.data));
      if (poller) {
        env.clearInterval(poller);
        poller = null;
      }
      tell(count(state));
    };
    source.addEventListener('snapshot', fold('snapshot'));
    source.addEventListener('patch', fold('patch'));
    source.addEventListener('attention', (e) => listen({event: JSON.parse(e.data)}));
    // EventSource retries a dropped connection itself; CLOSED means the gateway refused it.
    source.onerror = () => {
      if (source && source.readyState === 2) fallBack();
    };
  }

  connect();
  return {
    current: () => last,
    close() {
      if (source) source.close();
      env.clearInterval(poller);
      env.clearTimeout(retry);
    },
  };
}
