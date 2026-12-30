// The child pane: the child's header, its prompt cards and links, a scratch shell's view, and the
// New child form, drawn with the components into the pane's boxes.
import {
  html,
  render,
  useState,
  useEffect,
  useRef,
  Badge,
  Button,
  CiWaitBadge,
  Empty,
  Field,
  Input,
  Select,
  Textarea,
  StateDot,
  LifecycleStrip,
  ProviderFields,
  useSpawnChoices,
  useHarnesses,
  confirmModal,
  registry,
} from 'devbox/ui';
import * as P from '../ui/session/provider-model.js';
import {cardPr} from '../ui/session/home-model.js';
import {M, ws, isPhone, cardsOn, hideKey} from './state.js';
import {post} from './dom.js';
import {select, showMessages} from './index.js';
import {holding} from './typing.js';
import {Prompt, takeFocus, shownPrompt} from './prompt-cards.js';
import {PrPills, WorkItemPill, SessionMenu} from './pills.js';
import {showRailError} from './rail.js';

let shellShown = null,
  shellLoad = null,
  shellViewer = null; // the shell last shown, its frame's load, and its part of ctx.viewer
const viewer = (crypto.randomUUID && crypto.randomUUID()) || String(Math.random());

export function renderChild() {
  const n = ws.state.nodes[ws.selected];
  render(
    html`
      <${Header} n=${n} />
    `,
    ws.header,
  );
  ws.termBox.hidden = !!ws.ctx.prefs.get(hideKey(), false) && cardsOn();
  render(
    html`
      <${Links} key=${n.name} child=${n.name} rev=${linksRev(n)} />
    `,
    ws.linksBox,
  );
  renderCards(n);
}

// Which links are pending, not how many: one acknowledged and another queued between two updates
// leaves the count alone. An older gateway sends only the count.
const linksRev = (n) => (n.link_ids ? n.link_ids.join(',') : String(n.links || 0));

// Title, name and ⋯, then state, agent and branch, the attention reason, PRs, the typing chip, work
// item and unread mail, then the lifecycle strip with a line per PR when there are several.
function Header({n}) {
  const Reason = registry.get('attention-reason');
  const prs = M.prList(n).map(cardPr).filter(Boolean);
  const parts = [n.state + (n.agents && n.agents[0] ? ' · ' + n.agents[0].agent : '')];
  if (n.branch) parts.push(n.branch);
  return html`
    <div class="ws-title">
      <${StateDot} state=${n.state} />
      <strong>${n.title || n.name}</strong>
      ${
        n.title &&
        html`
          <span class="muted">${n.name}</span>
        `
      }
      <div class="ws-actions"><${SessionMenu} key=${n.name} n=${n} inHeader /></div>
    </div>
    <div class="ws-bar">
      <span>${parts.join(' · ')}</span>
      ${
        n.attention &&
        html`
          <${Reason}
            att=${n.attention}
            todo=${n.todo && n.todo.total ? [n.todo.done, n.todo.total] : undefined}
            prs=${prs}
          />
        `
      }
      <${CiWaitBadge} ciWait=${n.ci_wait} />
      <${PrPills} node=${n} />
      <${TypingChip} n=${n} />
      <${WorkItemPill} item=${n.work_item} />
      ${
        n.unread > 0 &&
        html`
          <${Button} size="sm" icon="message" title="Open the message thread" onClick=${() => showMessages(n.name)}>
            ${n.unread}
          <//>
        `
      }
    </div>
    ${
      n.attention &&
      html`
        <div class="ws-life"><${LifecycleStrip} att=${n.attention} prs=${prs} /></div>
      `
    }
  `;
}

// The one typing signal. Its slot is always there (hidden, not removed), so it never moves the layout.
function TypingChip({n}) {
  const t = M.typing(n, ws.typingHolder, holding(n.name));
  return html`
    <span class="ws-typing-chip" style=${{visibility: t.chip ? 'visible' : 'hidden'}}>
      <${Badge}
        tone=${t.mine ? 'accent' : undefined}
        title=${t.note || (t.mine ? 'Your keys go to this child; its message nudges wait until you stop.' : '')}
      >
        ${t.chip || '⌨ typing'}
      <//>
    </span>
  `;
}

function renderCards(n) {
  if (!cardsOn()) {
    render(null, ws.cards);
    return;
  }
  const prompts = (n.prompts || []).filter((p) => shownPrompt(n, p));
  takeFocus(n, prompts);
  render(
    prompts.length
      ? prompts.map(
          (p) => html`
            <${Prompt} key=${n.name + '/' + p.id} prompt=${p} node=${n} />
          `,
        )
      : html`
          <${Empty} title="No pending prompt." />
        `,
    ws.cards,
  );
}

// Opens a scratch shell and shows it; resolves to the error to show, or '' when it opened.
export async function openShell() {
  let r;
  try {
    r = await post('/api/sessions/' + encodeURIComponent(ws.ctx.pm) + '/shell');
  } catch (e) {
    r = {ok: false, data: {error: (e && e.message) || 'network error'}};
  }
  if (!r.ok) return 'Could not open a shell: ' + ((r.data && r.data.error) || 'failed');
  select(r.data.name);
  return '';
}

// A scratch shell: its name and environment with Open full page, Close view and End shell over its
// own terminal frame, which loads once per shell shown.
export function renderShell() {
  const name = ws.selected;
  render(
    html`
      <${ShellHead} name=${name} sh=${ws.state.nodes[name]} />
    `,
    ws.shellTitle,
  );
  if (shellShown !== name) unloadShell();
  shellShown = name;
  syncShell();
}

export function initShell() {
  shellViewer = ws.ctx.viewer.register({drop: unloadShell, changed: syncShell});
}

// Tells the page's viewer whether the shell is on screen, and loads its terminal when it may connect. A
// frame with no layout box waits: it would load at a small size.
export function syncShell() {
  if (shellLoad && M.frameReplaced(shellLoad.uid, ws.state.nodes[shellShown])) unloadShell();
  const shown =
    !!shellShown && ws.mode === 'child' && ws.selected === shellShown && !!ws.shellFrame.getClientRects().length;
  shellViewer.set(shellShown ? {[shellShown]: shown} : {});
  if (shown && !shellLoad && shellViewer.mayAttach(shellShown)) loadShell(shellShown);
}

async function loadShell(name) {
  const load = (shellLoad = {uid: (ws.state.nodes[name] || {}).uid});
  const res = await fetch('/api/sessions/' + encodeURIComponent(name)).catch(() => null);
  const info = res && res.ok ? await res.json().catch(() => ({})) : {};
  if (shellLoad === load && info.uid) ws.shellFrame.src = shellViewer.url('/s/' + info.uid + '/');
}

function unloadShell() {
  shellLoad = null;
  ws.shellFrame.removeAttribute('src');
}

function ShellHead({name, sh}) {
  return html`
    <strong>${name}</strong>
    ${
      sh.environment &&
      html`
        <span class="muted">${sh.environment}</span>
      `
    }
    <a class="dx-btn sm" href=${M.terminalHref(name, ws.ctx.pm, isPhone())}>Open full page ↗</a>
    <${Button} size="sm" title="The shell keeps running; open it again from Shells" onClick=${() => select(null)}>
      Close view
    <//>
    <${Button} size="sm" variant="danger" onClick=${() => endShell(name)}>End shell<//>
  `;
}

async function endShell(name) {
  if (
    !(await confirmModal('End shell "' + name + '"? Its terminal and anything running in it are closed.', {
      confirm: 'End shell',
      danger: true,
    }))
  )
    return;
  try {
    const r = await fetch('/api/sessions/' + encodeURIComponent(name), {method: 'DELETE'});
    if (!r.ok) throw new Error('HTTP ' + r.status);
  } catch (e) {
    showRailError('Could not end shell ' + name + ': ' + ((e && e.message) || 'network error'));
    return;
  }
  shellShown = null;
  unloadShell();
  select(null);
}

// --- New child -------------------------------------------------------------
export function renderForm() {
  render(
    html`
      <${NewChild} />
    `,
    ws.formBox,
  );
}

// Leaving the form drops what was typed in it.
function closeForm(next) {
  render(null, ws.formBox);
  select(next);
}

// Only what was filled in is sent, checked the way `devbox spawn` checks it (M.spawnBody). The child
// starts in its parent's environment, on that environment's default provider unless another is picked.
function NewChild() {
  const environment = (ws.state.nodes[ws.ctx.pm] || {}).environment || '';
  const {envs, providers, error: loadError} = useSpawnChoices();
  const {harnesses, error: harnessError, retry: retryHarnesses} = useHarnesses(environment);
  const env = (envs || []).find((e) => e.name === environment);
  const [f, setF] = useState({
    name: '',
    agent: 'claude',
    provider: 'plan',
    model: '',
    effort: '',
    permission_mode: '',
    worktree: '',
    cwd: '',
    prompt: '',
  });
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const alertBox = useRef(null);
  useEffect(() => {
    if (error && alertBox.current) alertBox.current.focus();
  }, [error]); // the submit button keeps focus otherwise
  useEffect(() => {
    if (!envs) return;
    setF((g) => {
      const usable = P.availableHarnesses(harnesses).some((h) => h.id === g.agent);
      const next = g.agent && !usable ? {...g, agent: P.harnessFor('', harnesses).id} : g;
      return P.onceLoaded(next, env, providers, harnesses);
    });
  }, [envs, providers, harnesses]);
  const set = (k) => (v) => setF(childForm(f, k, v, env, providers, harnesses));
  const submit = async (e) => {
    e.preventDefault();
    setError('');
    let body;
    try {
      body = M.spawnBody(ws.ctx.pm, f, harnesses);
    } catch (err) {
      setError(err.message);
      return;
    }
    setBusy(true);
    try {
      const r = await post('/api/spawn', body);
      if (!r.ok) {
        setError((r.data && r.data.error) || 'Could not start the child');
        return;
      }
      closeForm(r.data.name);
    } catch (err) {
      setError('Could not start the child (' + ((err && err.message) || 'network error') + ').');
    } finally {
      setBusy(false);
    }
  };
  return html`
    <form class="ws-newform" onSubmit=${submit}>
      <strong>New child of ${ws.ctx.pm}</strong>
      <${Field} id="nc-name" label="Name (optional)">
        <${Input}
          id="nc-name"
          value=${f.name}
          onInput=${set('name')}
          placeholder="generated from the parent when empty"
        />
      <//>
      <${Field} id="nc-agent" label="Agent">
        <${Select}
          id="nc-agent"
          value=${f.agent}
          options=${P.agentChoices(harnesses, false)}
          onChange=${set('agent')}
        />
      <//>
      <${ProviderFields}
        id="nc"
        agent=${f.agent}
        environment=${environment}
        providers=${providers}
        provider=${f.provider}
        model=${f.model}
        onProvider=${set('provider')}
        onModel=${set('model')}
        hint="Children never inherit the parent’s provider."
        harnesses=${harnesses}
      />
      ${
        P.effortShown(f.agent, f.provider, harnesses) &&
        html`
          <${Field} id="nc-effort" label="Effort">
            <${Select}
              id="nc-effort"
              value=${f.effort}
              options=${P.effortOptions(f.agent, harnesses)}
              onChange=${set('effort')}
            />
          <//>
        `
      }
      ${
        (P.harnessFor(f.agent, harnesses).permission_modes || []).length > 0 &&
        html`
          <${Field} id="nc-mode" label="Permission mode">
            <${Select}
              id="nc-mode"
              value=${f.permission_mode}
              options=${P.permissionOptions(f.agent, harnesses)}
              onChange=${set('permission_mode')}
            />
          <//>
        `
      }
      <${Field} id="nc-worktree" label="Worktree branch (optional)">
        <${Input}
          id="nc-worktree"
          value=${f.worktree}
          onInput=${set('worktree')}
          placeholder="feat/x: a new worktree beside the parent’s repository"
        />
      <//>
      <${Field} id="nc-cwd" label="Working directory (optional)">
        <${Input} id="nc-cwd" value=${f.cwd} onInput=${set('cwd')} placeholder="instead of a worktree" />
      <//>
      <${Field} id="nc-prompt" label="Prompt">
        <${Textarea} id="nc-prompt" value=${f.prompt} onInput=${set('prompt')} />
      <//>
      <div class="ws-actions">
        <${Button} type="submit" variant="primary" loading=${busy}>Start child<//>
        <${Button} onClick=${() => closeForm(null)}>Cancel<//>
      </div>
      ${
        (error || loadError || harnessError) &&
        html`
          <div role="alert" tabindex="-1" ref=${alertBox}>
            <${Empty}
              err
              title=${error || loadError || harnessError}
              action=${
                harnessError &&
                html`
                  <${Button} size="sm" aria-label="Retry reading the agent choices" onClick=${retryHarnesses}>Retry<//>
                `
              }
            />
          </div>
        `
      }
    </form>
  `;
}

// The form after field K is set to V. Another agent drops a permission mode it doesn't support.
function childForm(f, k, v, env, providers, harnesses) {
  const next = P.withField(f, k, v, env, providers, harnesses);
  const modes = P.harnessFor(v, harnesses).permission_modes || [];
  return k === 'agent' && !modes.includes(next.permission_mode) ? {...next, permission_mode: ''} : next;
}

// --- links an agent asked this viewer to open; claim-once, as in the sidebar's list for this session ---
// Read again whenever the child's pending links change (rev); a response for a child no longer shown is dropped.
// A failed read keeps the links it had and offers Retry.
function Links({child, rev}) {
  const [links, setLinks] = useState([]);
  const [error, setError] = useState('');
  const [again, setAgain] = useState(0);
  useEffect(() => {
    let live = true;
    if (!rev || rev === '0') {
      setLinks([]);
      setError('');
      return undefined;
    }
    readLinks(child).then(
      (list) => {
        if (live) {
          setLinks(list);
          setError('');
        }
      },
      (e) => {
        if (live) setError('Could not read the links from agents (' + ((e && e.message) || 'network error') + ').');
      },
    );
    return () => {
      live = false;
    };
  }, [child, rev, again]);
  const retry = html`
    <${Button} size="sm" onClick=${() => setAgain(again + 1)}>Retry<//>
  `;
  return html`
    ${
      error &&
      html`
        <${Empty} err title=${error} action=${retry} />
      `
    }
    ${
      links.length > 0 &&
      html`
        <div class="muted">Links from agents</div>
      `
    }${links.map(
      (item) => html`
        <div key=${item.id} class="ws-link">
          <span>${item.url}</span>
          <${Button} size="sm" onClick=${() => openLink(child, item).then(() => setAgain(again + 1))}>Open link<//>
        </div>
      `,
    )}
  `;
}

async function readLinks(child) {
  const r = await fetch('/api/sessions/' + encodeURIComponent(child) + '/links?viewer=' + viewer + '&active=1');
  if (!r.ok) throw new Error('HTTP ' + r.status);
  return (await r.json()).links || [];
}

// Claims the link, sends the tab opened in the click there, then acknowledges it. A tab that never
// got the page is closed; a failed acknowledgment leaves the opened page and says so.
async function openLink(child, item) {
  const tab = window.open('about:blank', '_blank'); // inside the click, so it isn't blocked
  let claim;
  try {
    claim = await post('/api/sessions/' + encodeURIComponent(child) + '/links/claim', {id: item.id, viewer});
  } catch (e) {
    if (tab) tab.close();
    showRailError('Could not open the link: ' + ((e && e.message) || 'network error'));
    return;
  }
  if (!claim.ok || !claim.data.claimed) {
    if (tab) tab.close();
    return;
  }
  if (tab) {
    tab.opener = null;
    tab.location = claim.data.url;
  }
  try {
    await post('/api/sessions/' + encodeURIComponent(child) + '/links/ack', {
      id: item.id,
      viewer,
      status: tab ? 'opened' : 'blocked',
    });
  } catch (e) {
    showRailError('The link opened, but devbox was not told (' + ((e && e.message) || 'network error') + ').');
  }
}
