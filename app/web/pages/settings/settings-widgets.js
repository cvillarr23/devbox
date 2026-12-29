// Settings > Widgets, the pure part: which widgets there are, from GET /api/widgets and the stored
// layout. The pane itself is in settings-panes.js.
(function (root) {
  // The built-in widgets' titles, as each registers it; the files only give the id.
  const TITLES = {
    needs: 'Needs me',
    todo: 'Agent todo',
    activity: 'Activity',
    notes: 'Notes',
    work: 'Work',
    settings: 'Session settings',
    agents: 'Agents',
    usage: 'Usage',
  };
  const LEVELS = [
    ['worker', 'Worker sessions'],
    ['pm', 'PM sessions'],
  ];

  // [{id, name, order, builtIn}] for FILES ("05-needs.js", as /api/widgets lists the built-in ones) and
  // every id a level of STORED (widgets.layout) names that no file does: a plugin's widget, which the
  // gateway doesn't list. Keeping those means a save never drops them from the order.
  function widgetsFrom(files, stored) {
    const builtIn = (files || [])
      .map((file) => /^(\d+)-([\w-]+)\.js$/.exec(file))
      .filter(Boolean)
      .map(([, n, id]) => ({id, name: TITLES[id] || id, order: Number(n), builtIn: true}));
    const known = new Set(builtIn.map((w) => w.id));
    const named = Object.values(stored || {}).flatMap((level) => (level && level.order) || []);
    const extra = [...new Set(named)]
      .filter((id) => !known.has(id))
      .map((id) => ({id, name: id, order: 1000, builtIn: false}));
    return [...builtIn, ...extra];
  }

  const helpers = {TITLES, LEVELS, widgetsFrom};
  if (typeof module !== 'undefined') module.exports = helpers;
  root.devboxSettingsWidgets = helpers;
})(typeof window !== 'undefined' ? window : globalThis);
