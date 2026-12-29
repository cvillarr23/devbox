// When the terminal may use the clipboard, without the system.

/**
 * The text that a program in the terminal copies with OSC 52 (DATA is `SELECTION;BASE64`), or null. It is null
 * for `?` too, which asks for the clipboard: what the user copied elsewhere is not the program's to read.
 */
export function copiedText(data) {
  const encoded = data.slice(data.indexOf(';') + 1);
  if (!encoded || encoded === '?') return null;
  try {
    const bytes = Uint8Array.from(atob(encoded), (char) => char.charCodeAt(0));
    return new TextDecoder('utf-8', {fatal: true}).decode(bytes);
  } catch {
    return null; // not base64, or not text
  }
}

const KEYS = {KeyC: 'copy', KeyV: 'paste'};

/**
 * 'copy' or 'paste' for Ctrl+Shift+C and Ctrl+Shift+V, as in other Linux terminals, else null. On macOS the
 * Edit menu has Cmd+C and Cmd+V.
 */
export function clipboardAction({type, code, ctrlKey, shiftKey, altKey, metaKey}, isMac) {
  if (isMac || type !== 'keydown' || !ctrlKey || !shiftKey || altKey || metaKey) return null;
  return KEYS[code] ?? null;
}
