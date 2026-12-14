// Syncs text between the user's clipboard and devbox Chrome through noVNC's Clipboard panel,
// which noVNC itself never connects to the browser clipboard. The panel's iframe is same-origin.
// Clipboard text stays in the page and the VNC websocket; it is never logged or sent to devbox's API.
(function (root) {
  const FIELD = 'noVNC_clipboard_text';

  function bridge(field, win, clipboard) {
    const setValue = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), 'value').set;
    let last = '';      // the text both sides last agreed on, so neither direction echoes
    let unwritten = ''; // remote text the browser refused (page unfocused); retried on focus

    async function write(text) {
      try { await clipboard.writeText(text); unwritten = ''; } catch (e) { unwritten = text; }
    }

    // The remote clipboard arrives as a programmatic `value` assignment on the textarea.
    Object.defineProperty(field, 'value', {
      configurable: true,
      get() { return Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), 'value').get.call(field); },
      set(text) {
        setValue.call(field, text);
        if (text && text !== last) { last = text; write(text); }
      },
    });

    async function pull() {
      if (unwritten) await write(unwritten);
      let text = '';
      try { text = await clipboard.readText(); } catch (e) { return; }
      if (!text || text === last) return;
      last = text;
      setValue.call(field, text);
      field.dispatchEvent(new win.Event('change')); // noVNC sends the field's text to x11vnc
    }

    return {pull};
  }

  function attach(frame, clipboard) {
    clipboard = clipboard || (root.navigator && root.navigator.clipboard);
    if (!clipboard || !clipboard.readText || !clipboard.writeText) return;
    frame.addEventListener('load', () => {
      let doc, win;
      try { doc = frame.contentDocument; win = frame.contentWindow; } catch (e) { return; }
      const field = doc && doc.getElementById(FIELD);
      if (!field) return;
      const {pull} = bridge(field, win, clipboard);
      const sync = () => pull().catch(() => {});
      win.addEventListener('focus', sync);
      doc.addEventListener('pointerenter', sync);
      root.addEventListener('focus', sync);
      sync();
    });
  }

  const api = {bridge, attach};
  if (typeof module !== 'undefined') module.exports = api;
  root.devboxBrowserClipboard = api;
})(typeof window !== 'undefined' ? window : globalThis);
