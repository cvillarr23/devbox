// Dashboard error reports: window.onerror and unhandled rejections, queued as `error.exception` events on the
// shared telemetry queue (telemetry.js), which posts them to /api/telemetry/ui. Only a type and a hash of our own function name leave the page: no message, no
// stack text, no URL. A frame from a data: or blob: URL, a vendor script or an extension is dropped.
import {devboxTelemetry} from './telemetry.js';

const OWN = /^(?:https?:\/\/[^/]+)?\/static\/(?:[^/]+\/)?(?:ui|pages|widgets|pm-workspace)\//;
const TYPES = {
  Error: 'exception',
  TypeError: 'typeerror',
  ReferenceError: 'referenceerror',
  SyntaxError: 'syntaxerror',
};
const MAX_PER_PAGE = 20;
const ANONYMOUS = '<anonymous>';

// The error's catalog exception type: a built-in name we know, else `other`.
export const excType = (error) => TYPES[error && error.name] || 'other';

// The innermost own `function` of a V8 or Firefox/Safari stack, '' when the top frame is not ours,
// or null when the error must be dropped (a data: or blob: script).
export function ownFunction(stack) {
  const lines = String(stack || '')
    .split('\n')
    .filter((l) => /(?:\bat |@)/.test(l));
  for (const line of lines) {
    if (/\b(?:data|blob):/.test(line)) return null;
    const m = /^\s*(?:at\s+)?(.*?)\s*[@(]?((?:https?:\/\/|\/)[^\s)]*?):\d+:\d+\)?\s*$/.exec(line);
    if (m && OWN.test(m[2]))
      return (
        (m[1] || ANONYMOUS)
          .replace(/^async\s+/, '')
          .split(/[\s.]/)
          .pop() || ANONYMOUS
      );
  }
  return '';
}

// The first 8 hex characters of SHA-256 of TEXT.
export async function hash8(text, subtle = globalThis.crypto && globalThis.crypto.subtle) {
  const bytes = new Uint8Array(await subtle.digest('SHA-256', new TextEncoder().encode(text)));
  return Array.from(bytes.slice(0, 4), (b) => b.toString(16).padStart(2, '0')).join('');
}

// The event for ERROR, or null when it must not be reported.
export async function errorEvent(error, subtle) {
  const fn = ownFunction(error && error.stack);
  if (fn === null) return null;
  return {
    name: 'error.exception',
    fields: {exc_type: excType(error), frame: await hash8('web:' + (fn || '<external>'), subtle)},
  };
}

// Reports errors from WIN to queue(event), at most MAX_PER_PAGE a page. Returns a function that stops it.
export function installErrorReporter(win, queue, subtle) {
  let sent = 0;
  const report = async (error) => {
    if (sent >= MAX_PER_PAGE) return;
    try {
      const event = await errorEvent(error, subtle);
      if (!event) return;
      sent += 1;
      queue(event);
    } catch (e) {
      /* a report must never raise */
    }
  };
  const onError = (e) => report(e.error);
  const onRejection = (e) => report(e.reason);
  win.addEventListener('error', onError);
  win.addEventListener('unhandledrejection', onRejection);
  return () => {
    win.removeEventListener('error', onError);
    win.removeEventListener('unhandledrejection', onRejection);
  };
}

export const startErrorReports = () => installErrorReporter(window, devboxTelemetry.event);
