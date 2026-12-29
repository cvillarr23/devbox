// The session page's shared-browser panel and its "Links from agents" section. One acknowledged link
// request is owned by one viewer at a time.
import {render} from 'preact';
import {html} from '../base/html.js';
import {Button} from '../base/button.js';
import {Empty} from '../base/states.js';
import {List, Row} from '../containers/list.js';
import {Section} from '../containers/section.js';
import {attach} from './browser-clipboard.js';

const POLL_MS = 1500;
const VNC_URL = '/browser/vnc.html?autoconnect=true&resize=scale&path=browser/websockify';

// The links agents asked this viewer to open; each row opens its own in a new tab.
export function LinksSection({links, onOpen}) {
  return html`
    <${Section} title="Links from agents">
      ${
        links.length
          ? html`
              <${List}>
                ${links.map(
                  (item) => html`
                    <${Row}
                      key=${item.id}
                      title=${item.url}
                      trail=${html`
                        <${Button} size="sm" onClick=${() => onOpen(item)}>Open link<//>
                      `}
                    />
                  `,
                )}
              <//>
            `
          : html`
              <${Empty} title="No pending links" />
            `
      }
    <//>
  `;
}

// API is the page's session API (path, opts) -> {ok, data}; TERM the page's terminal frame, which
// takes no keys while the panel covers it; FOCUS_TERMINAL gives it the keyboard back.
export function mount({api, term, focusTerminal}) {
  const viewer = crypto.randomUUID();
  const panel = document.getElementById('browser-panel');
  const frame = document.getElementById('browser-frame');
  const error = document.getElementById('browser-error');
  const toggle = document.getElementById('browser-toggle');
  attach(frame);
  // It sits above the widget host's stack, outside its render root.
  const box = document.createElement('div');
  document.getElementById('widgets').prepend(box);
  let lastRemote = Date.now() / 1000,
    busy = false;
  const seen = new Set();

  async function browserRequest(method) {
    const r = await fetch('/api/browser', {
      method,
      headers: {'Content-Type': 'application/json'},
      ...(method === 'POST' ? {body: '{}'} : {}),
    });
    const data = await r.json();
    if (!r.ok) throw new Error(data.error || 'Browser unavailable');
    return data;
  }

  // The panel overlays the terminal, so while it is open the terminal takes no keys. The PM workspace
  // keeps its own terminal state. Closing leaves a terminal on the Widgets tab inert.
  function setPanelHidden(hidden) {
    panel.hidden = hidden;
    if (document.body.classList.contains('ws')) return;
    if (!hidden && document.activeElement === term) term.blur();
    term.inert = !hidden || document.body.classList.contains('sv-widgets');
  }

  async function show(start = true) {
    setPanelHidden(false);
    try {
      if (start) await browserRequest('POST');
      if (!frame.getAttribute('src')) frame.src = VNC_URL;
      error.textContent = '';
    } catch (e) {
      error.textContent = e.message;
    }
  }

  toggle.onclick = () => show();
  document.getElementById('browser-hide').onclick = () => {
    setPanelHidden(true);
    focusTerminal();
  };
  document.getElementById('browser-stop').onclick = async () => {
    try {
      await browserRequest('DELETE');
      frame.removeAttribute('src');
      setPanelHidden(true);
      focusTerminal();
    } catch (e) {
      error.textContent = e.message;
    }
  };

  const ack = (id, status) => api('/links/ack', {method: 'POST', body: {id, viewer, status}});

  async function open(item, manual) {
    // Reserve a blank tab synchronously during a user click; a delayed open may be blocked.
    const tab = manual ? window.open('about:blank', '_blank') : null;
    try {
      const claim = await api('/links/claim', {method: 'POST', body: {id: item.id, viewer}});
      if (!claim.ok || !claim.data.claimed) {
        if (tab) tab.close();
        return;
      }
      const destination = tab || window.open('about:blank', '_blank');
      if (destination) {
        destination.opener = null;
        destination.location = claim.data.url;
        await ack(item.id, 'opened');
      } else await ack(item.id, 'blocked');
    } catch (e) {
      if (tab) tab.close();
    }
  }

  async function poll() {
    if (busy) return;
    busy = true;
    try {
      const active = document.visibilityState === 'visible' && document.hasFocus();
      const r = await api(`/links?viewer=${viewer}&active=${active ? 1 : 0}`);
      if (!r.ok) return;
      // A native Mac gateway has no Xvfb: links open in the viewer's own browser instead.
      toggle.hidden = r.data.browser.available === false;
      if (r.data.last_remote_open > lastRemote) {
        lastRemote = r.data.last_remote_open;
        await show(false);
      }
      render(
        html`
          <${LinksSection} links=${r.data.links} onOpen=${(item) => open(item, true)} />
        `,
        box,
      );
      for (const item of r.data.links) {
        if (item.status === 'pending' && item.can_claim && !seen.has(item.id)) {
          seen.add(item.id);
          await open(item, false);
        }
      }
    } finally {
      busy = false;
    }
  }

  poll().catch(() => {});
  setInterval(() => poll().catch(() => {}), POLL_MS);
}
