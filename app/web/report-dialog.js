// "Report a problem": review the redacted report, then open a prefilled GitHub issue in this browser.
// The server builds and redacts every byte (POST /api/report); the dialog shows `body` exactly as the link carries it.
(function (root) {
  const ALL = ['version', 'doctor', 'environment', 'sessions', 'errors'];
  // Sessions and errors can name work projects, so they start unchecked unless one session was picked.
  const DEFAULTS = ['version', 'doctor', 'environment'];

  const initialState = (session) => ({
    session: session || null, names: false, title: '',
    selected: session ? ALL.slice() : DEFAULTS.slice(),
  });
  const withSection = (selected, id, on) => ALL.filter((i) => (i === id ? on : selected.includes(i)));
  const requestBody = (state) => ({sections: state.selected, session: state.session, names: state.names, title: state.title});
  const needsClipboard = (preview) => typeof preview.full === 'string';

  async function fetchPreview(state) {
    const res = await fetch('/api/report', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                            body: JSON.stringify(requestBody(state))});
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Could not build the report');
    return data;
  }

  function field(label, input) {
    const wrap = document.createElement('label');
    wrap.style.cssText = 'display:flex;gap:.5rem;align-items:center';
    wrap.append(input, label);
    return wrap;
  }

  function open(options) {
    const state = initialState(options && options.session);
    let preview = null;
    const dialog = document.createElement('dialog');
    dialog.style.cssText = 'max-width:min(720px,94vw);width:100%;background:var(--panel);color:var(--fg);border:1px solid var(--border);border-radius:12px';
    const intro = document.createElement('p');
    intro.textContent = 'This opens a public issue on GitHub in your browser, signed in as you. Secrets, emails and home paths are removed, but read the text first: nothing is sent until you submit on GitHub.';
    const title = Object.assign(document.createElement('input'), {placeholder: 'Issue title (optional)'});
    title.style.width = '100%';
    const boxes = document.createElement('div');
    const names = Object.assign(document.createElement('input'), {type: 'checkbox'});
    const text = document.createElement('textarea');
    text.readOnly = true;
    text.rows = 14;
    text.style.cssText = 'width:100%;font:12px/1.4 ui-monospace,monospace;background:var(--bg);color:var(--fg);border:1px solid var(--border);border-radius:8px';
    const note = document.createElement('p');
    note.setAttribute('role', 'status');
    const actions = document.createElement('div');
    actions.style.cssText = 'display:flex;gap:.7rem;justify-content:flex-end';
    const submit = Object.assign(document.createElement('button'), {textContent: 'Open GitHub issue', disabled: true});
    const cancel = Object.assign(document.createElement('button'), {textContent: 'Cancel', type: 'button'});
    actions.append(cancel, submit);

    async function refresh() {
      submit.disabled = true;
      note.textContent = 'Building the report…';
      try {
        preview = await fetchPreview(state);
        text.value = preview.body;
        note.textContent = needsClipboard(preview)
          ? 'Too long for a link: the issue gets this summary, and the full report is copied to your clipboard to paste below it.' : '';
        submit.disabled = false;
      } catch (e) { preview = null; note.textContent = e.message; }
    }
    function addBox(id, titleText) {
      const box = Object.assign(document.createElement('input'), {type: 'checkbox', checked: state.selected.includes(id)});
      box.onchange = () => { state.selected = withSection(state.selected, id, box.checked); refresh(); };
      boxes.append(field(titleText, box));
    }
    for (const [id, label] of [['version', 'devbox version and install'], ['doctor', 'doctor: tools and confinement'],
                               ['environment', 'environment shape (names only)'], ['sessions', 'session states'],
                               ['errors', 'recent errors']]) addBox(id, label);
    names.onchange = () => { state.names = names.checked; refresh(); };
    title.onchange = () => { state.title = title.value; refresh(); };
    submit.onclick = async () => {
      if (!preview) return;
      // The link opens inside the click so popup blockers allow it; the preview is already fetched.
      window.open(preview.url, '_blank', 'noopener');
      if (needsClipboard(preview)) {
        try { await navigator.clipboard.writeText(preview.full); note.textContent = 'Full report copied: paste it into the issue.'; }
        catch (e) { note.textContent = 'Could not reach the clipboard: run devbox report in a terminal for the full text.'; return; }
      }
      dialog.close();
    };
    cancel.onclick = () => dialog.close();
    dialog.addEventListener('close', () => dialog.remove());
    dialog.append(intro, title, boxes, field('Show real session names', names), text, note, actions);
    document.body.append(dialog);
    dialog.showModal();
    refresh();
  }

  const api = {ALL, DEFAULTS, initialState, withSection, requestBody, needsClipboard, open};
  if (typeof module !== 'undefined') module.exports = api;
  root.devboxReport = api;
})(typeof window !== 'undefined' ? window : globalThis);
