// Settings > Telemetry > View next push, the pure part: what the dialog shows for GET /api/telemetry/preview.
// The dialog itself is in telemetry-preview.js.
(function (root) {
  const OFF_NOTE = 'Nothing is sent while telemetry is off. This is what the next push would hold.';
  const DEV_NOTE = 'DEVBOX_TELEMETRY_DEV is set: a push may go to a loopback address.';
  const FILE = 'devbox-telemetry-next-push.json';

  // The body without the view fields, as the exact pretty JSON `devbox telemetry show` prints.
  function text(data) {
    const {consent, dev, ...body} = data;
    return JSON.stringify(sorted(body), null, 2) + '\n';
  }

  function sorted(value) {
    if (Array.isArray(value)) return value.map(sorted);
    if (value && typeof value === 'object')
      return Object.fromEntries(
        Object.keys(value)
          .sort()
          .map((k) => [k, sorted(value[k])]),
      );
    return value;
  }

  // {text, notes, days}: notes are the lines above the body.
  function view(data) {
    const notes = [];
    if (!(data.consent && data.consent.enabled)) notes.push(OFF_NOTE);
    if (data.dev) notes.push(DEV_NOTE);
    return {text: text(data), notes, days: (data.rows || []).length};
  }

  const helpers = {view, text, FILE};
  if (typeof module !== 'undefined') module.exports = helpers;
  root.devboxSettingsTelemetryPreview = helpers;
})(typeof window !== 'undefined' ? window : globalThis);
