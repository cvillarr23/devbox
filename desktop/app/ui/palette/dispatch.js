// One key event against the effective keymap. No DOM, so node tests cover it.
import {commandForEvent} from './keymap.js';

/**
 * Runs the command EVENT asks for and keeps the key from the browser and the terminal. Returns
 * false, without touching EVENT, when there is no command or a dialog owns the keyboard.
 */
export function dispatchKey(event, keymap, run, {blocked = false} = {}) {
  if (blocked || event.defaultPrevented) return false;
  const command = commandForEvent(keymap, event);
  if (!command) return false;
  event.preventDefault();
  event.stopPropagation();
  run(command);
  return true;
}
