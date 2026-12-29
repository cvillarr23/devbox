// Performance numbers the dashboard reports: how long a terminal switch took and how often the tree stream
// reconnected. They go through the shared queue in telemetry.js, so there is one timer and one POST path.
// Only a number and an env-type name leave the page: the gateway buckets the number and refuses anything
// the catalog doesn't declare.
import {devboxTelemetry} from './telemetry.js';

// The same list as ENV_TYPES in app/devbox/store/telemetry_catalog.py (a test compares them).
export const ENV_TYPES = ['local', 'ssh', 'kubernetes', 'other', 'unknown'];

const envName = (type) => (ENV_TYPES.includes(type) ? type : 'unknown');

// Times one terminal switch at a time, from the click to the terminal's first frame. A newer switch or a
// navigation away drops the one in flight, so a late frame of an abandoned switch is never reported.
export function createSwitchTimer({telemetry = devboxTelemetry, now = () => performance.now()} = {}) {
  let active = null;
  return {
    start(session) {
      active = {session, t0: now()};
    },
    finish(session, envType) {
      if (!active || active.session !== session) return;
      const seconds = (now() - active.t0) / 1000;
      active = null;
      if (Number.isFinite(seconds) && seconds >= 0) {
        telemetry.event({name: 'perf.terminal_switch_seconds', fields: {env_type: envName(envType)}, value: seconds});
      }
    },
    cancel() {
      active = null;
    },
    get active() {
      return active && active.session;
    },
  };
}

// Counts the tree stream's reconnects: an open that follows an error.
export function watchReconnects(stream, envType, telemetry = devboxTelemetry) {
  let dropped = false;
  stream.addEventListener('error', () => {
    dropped = true;
  });
  stream.addEventListener('open', () => {
    if (!dropped) return;
    dropped = false;
    telemetry.event({name: 'perf.ws_reconnect', fields: {env_type: envName(envType()), side: 'tree_stream'}});
  });
}

export const switchTimer = createSwitchTimer();
const envTypes = new Map();
export const rememberEnv = (session, type) => envTypes.set(session, type);
export const envOf = (session) => envTypes.get(session);
export const watchTree = (stream, pm) => watchReconnects(stream, () => envOf(pm));

if (typeof addEventListener === 'function') addEventListener('pagehide', () => switchTimer.cancel());
