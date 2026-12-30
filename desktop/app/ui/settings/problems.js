// Sentences for the settings that the core could not read. The core names each key (such as
// `terminal.font_size`) and says whether the whole file was unreadable.
const KEY_NAMES = {
  startup: 'Startup settings',
  'startup.open_on': 'Open the app on',
  prompts: 'Prompt settings',
  'prompts.show_cards': 'Answer prompts on cards',
  terminal: 'Terminal settings',
  'terminal.font_family': 'Font',
  'terminal.font_size': 'Font size',
  'terminal.option_as_meta': 'Option as Meta',
  notifications: 'Notification settings',
  'notifications.quiet_from': 'Quiet from',
  'notifications.quiet_to': 'Quiet until',
  'notifications.muted': 'Muted gateways',
};

function keyNote(key) {
  const name = KEY_NAMES[key];
  const named = name ? `${name} (${key})` : key;
  return {id: key, text: `The value of ${named} can’t be used; it uses the default until you change it.`};
}

/** Notes for UNREADABLE `{file, keys}`, each naming the file or key it is about. */
export function unreadableNotes({file, keys} = {}) {
  const notes = [];
  if (file)
    notes.push({
      id: 'file',
      text: 'The settings file couldn’t be read. The app uses the defaults and leaves the file as it is until you change a setting.',
    });
  for (const key of keys || []) notes.push(keyNote(key));
  return notes;
}
