// The quiet hours and the muted gateways as the settings section edits them.
const TIME = /^([01]\d|2[0-3]):[0-5]\d$/;

const isTime = (text) => text === '' || TIME.test(text);

export const timeError = (text) => (isTime(text) ? undefined : 'A time such as 22:00, or empty.');

/** DRAFT with each time that isn't one yet left as SAVED has it, which is what the core takes. */
export function savable(draft, saved) {
  const time = (name) => (isTime(draft[name]) ? draft[name] : saved[name]);
  return {...draft, quietFrom: time('quietFrom'), quietTo: time('quietTo')};
}

export function withGateway(muted, id, notify) {
  const others = muted.filter((other) => other !== id);
  return notify ? others : [...others, id];
}

const PERMISSIONS = {
  denied: 'Notifications are turned off for Devbox Desktop. Allow them in the system’s settings.',
  undecided: 'The system hasn’t allowed notifications yet. Answer its question to get them.',
};

/** What to say about the core's PERMISSION, or null when notifications work. */
export function permissionNote(permission) {
  if (permission?.kind === 'unavailable') return `Notifications can’t be shown. ${permission.reason}`;
  return PERMISSIONS[permission?.kind] || null;
}
