// Settings > Telemetry, the pure part: what the Send switch shows for GET /api/telemetry/consent.
// The block itself is in settings-sections.js.
(function (root) {
  const SWITCH_SOURCES = ['consent.json', 'default'];

  // {checked, disabled, note}: the switch is locked, with the reason, when anything but the stored choice decides.
  function view(consent) {
    if (consent.source === 'unpaired')
      return {checked: false, disabled: true, note: 'Pair this install with a collector below to send.'};
    const own = SWITCH_SOURCES.includes(consent.source);
    return {
      checked: !!consent.enabled,
      disabled: !own,
      note: own
        ? 'Off by default. Local stats never need it.'
        : `Set by ${consent.source === 'config.toml' ? 'config.toml' : consent.source}`,
    };
  }

  const helpers = {view};
  if (typeof module !== 'undefined') module.exports = helpers;
  root.devboxSettingsTelemetry = helpers;
})(typeof window !== 'undefined' ? window : globalThis);
