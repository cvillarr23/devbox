// Dashboard counts: `devboxTelemetry.feature(id)` notes that the user used a dashboard feature, and
// `event({name, fields, value?})` queues any other ready-made event: a perf event (perf-telemetry.js) or an error report (error-reports.js). What is queued is posted in one batch to /api/telemetry/ui every minute and when the page is hidden. The
// gateway counts them as ui.feature and drops an id the catalog doesn't list, so FEATURES is the same
// list as UI_FEATURES in app/devbox/store/telemetry_catalog.py (a test compares them). Only a fixed id is
// ever sent: no session name, text or path. A failed post keeps the ids for the next flush.
export const FEATURES = [
  'pm_maximize',
  'pm_rail',
  'prompt_card',
  'widget_needs',
  'widget_todo',
  'widget_activity',
  'widget_notes',
  'widget_ports',
  'widget_files',
  'widget_work',
  'widget_git',
  'widget_settings',
  'widget_agents',
  'widget_usage',
  'other',
];
export const FLUSH_MS = 60000;
export const MAX_QUEUED = 50; // the gateway counts at most this many per post

export function createTelemetry({post, setTimer = setInterval, clearTimer = clearInterval, features = FEATURES} = {}) {
  let queue = [];
  let timer = null;
  let sending = false;

  // The id as it counts: a listed id, else `other`, so a widget of a plugin counts as other.
  const named = (id) => (features.includes(id) ? id : 'other');

  function enqueue(event) {
    if (queue.length >= MAX_QUEUED) return;
    queue.push(event);
    if (timer === null) timer = setTimer(flush, FLUSH_MS);
  }

  const feature = (id) => enqueue({name: 'ui.feature', fields: {feature: named(id)}});

  async function flush() {
    if (sending || !queue.length) return;
    const batch = queue.splice(0, MAX_QUEUED);
    sending = true;
    try {
      const response = await post({events: batch});
      if (response && response.status >= 500) throw new Error('gateway unavailable'); // keep the batch, as for a network failure
    } catch (e) {
      queue = batch.concat(queue).slice(0, MAX_QUEUED); // network failure: try again at the next flush
    } finally {
      sending = false;
    }
  }

  // Stops the timer and drops what is queued, for a page that is going away or a test.
  function dispose() {
    if (timer !== null) clearTimer(timer);
    timer = null;
    queue = [];
  }

  return {feature, event: enqueue, flush, dispose};
}

function postJson(body) {
  return fetch('/api/telemetry/ui', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body),
    keepalive: true,
  });
}

const shared = createTelemetry({post: postJson});
export const devboxTelemetry = {feature: shared.feature, event: shared.event, flush: shared.flush};

if (typeof addEventListener === 'function' && typeof document !== 'undefined') {
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') shared.flush().catch(() => {});
  });
}
