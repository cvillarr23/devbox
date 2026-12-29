// Settings > General > Session layouts, the pure part: what each picker offers and shows, and the
// edits to the sessions.layouts value. The card is in settings-session-layouts-card.js; the gateway
// validates what is saved (app/devbox/store/pane_layouts.py).
(function (root) {
  const KINDS = [
    ['child', 'Child sessions'],
    ['pm', 'PM sessions'],
    ['manual', 'Sessions you start'],
  ];
  const DEFAULTS = {child: 'one', pm: 'three', manual: 'three'};
  const BUILT_IN = [
    {value: 'one', label: 'One pane: the agent'},
    {value: 'three', label: 'Three panes: agent, shell, htop'},
  ];
  const MAX_SIDE = 4;

  const customOf = (value) => (value && value.custom) || {};
  const chosen = (value, kind) => (value && value[kind]) || DEFAULTS[kind];
  const options = (value) => [...BUILT_IN, ...Object.keys(customOf(value)).map((name) => ({value: name, label: name}))];
  const choose = (value, kind, name) => ({...value, [kind]: name});

  // VALUE without the layout NAME; a kind that used it goes back to its default.
  function without(value, name) {
    const {[name]: _, ...custom} = customOf(value);
    const kept = Object.fromEntries(Object.entries(value).filter(([key, used]) => key === 'custom' || used !== name));
    return {...kept, custom};
  }

  // A draft is the editor's form: every field as typed.
  const newDraft = () => ({name: '', width: '70', side: [''], editing: false});
  const draftOf = (name, spec) => ({
    name,
    width: String(spec.agent_width),
    side: spec.side.map((pane) => pane.command),
    editing: true,
  });

  // Anything but digits is sent as typed, so the gateway's refusal names the problem.
  const widthOf = (text) => (/^\d+$/.test(text.trim()) ? Number(text) : text);
  const specOf = (draft) => ({
    agent_width: draft.side.length ? widthOf(draft.width) : 100,
    side: draft.side.map((command) => ({command})),
  });
  const withLayout = (value, draft) => ({...value, custom: {...customOf(value), [draft.name.trim()]: specOf(draft)}});

  // What the page itself must refuse: the gateway can't tell a new layout from a save over another one.
  function draftError(value, draft) {
    const name = draft.name.trim();
    if (!name) return 'Give the layout a name.';
    if (!draft.editing && Object.hasOwn(customOf(value), name)) return 'There is already a layout called ' + name + '.';
    return '';
  }

  // ERROR is the settings page's failed save, "key: message"; the reason when it was this card's.
  function refusalOf(error) {
    if (!error.startsWith('sessions.layouts: ')) return '';
    const message = error.slice('sessions.layouts: '.length);
    const reason = message.match(/a valid set of layouts \((.*)\)$/);
    return reason ? reason[1] : message;
  }

  const helpers = {
    refusalOf,
    KINDS,
    MAX_SIDE,
    customOf,
    chosen,
    options,
    choose,
    without,
    newDraft,
    draftOf,
    specOf,
    withLayout,
    draftError,
  };
  if (typeof module !== 'undefined') module.exports = helpers;
  root.devboxSettingsSessionLayouts = helpers;
})(typeof window !== 'undefined' ? window : globalThis);
