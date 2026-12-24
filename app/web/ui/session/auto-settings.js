// The per-session auto settings the card's ⋯ menu toggles: what each entry says and the meta patch it sends.

export const AUTO_SETTINGS = [
  {key: 'auto_nudge', icon: 'message', label: 'Auto-nudge when stalled'},
  {key: 'auto_approve_plans', icon: 'check', label: 'Auto-approve plans'}];

// The menu entries for SESSION: each says whether it is on, and run(patch) is called with the flipped value.
export const autoEntries = (session, run) => AUTO_SETTINGS.map(({key, icon, label}) => {
  const on = !!session[key];
  return {id: key, icon, label: label + (on ? ': on' : ': off'), run: () => run({[key]: !on})};
});

// PATCH body for the session's meta route.
export const metaBody = (patch) => JSON.stringify(patch);
