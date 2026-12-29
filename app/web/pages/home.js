// The home page: every session as a card (a row on a phone), grouped by attention level: Needs you,
// Check soon, On track and Idle (folded), the oldest attention first.
// Data comes from /api/sessions; home-model.js maps an entry to the session-card's props.
import {
  html,
  render,
  useState,
  useEffect,
  useRef,
  usePoll,
  registry,
  TopBar,
  PageActions,
  NewSessionModal,
  Badge,
  ContextBadge,
  StuckBadge,
  Button,
  SessionActions,
  KillDialog,
  LevelHeader,
  RollupBadge,
  Field,
  Input,
  Select,
  Seg,
  Section,
  List,
  Row,
  Dot,
  Time,
  WorkItem,
  Empty,
  ErrorRetry,
  Loading,
} from 'devbox/ui';
import * as H from '../ui/session/home-model.js';
import * as S from '../ui/session/cards-model.js';
import * as A from '../ui/session/attention-model.js';
import {attentionCommand, attentionError} from '../ui/session/session-actions.js';
import {joinPm} from '../ui/session/membership.js';
import {openReport} from '../ui/app/report-dialog.js';
import {mountUpdateBanner} from '../ui/app/update-banner.js';
import {mountChrome} from '../ui/app/attention-feed.js';
import {startErrorReports} from '../ui/app/error-reports.js';
startErrorReports();

const C = window.DEVBOX_CONFIG;
const viewUrl = (name) => `/view/${encodeURIComponent(name)}`;
const open = (url) => window.open(url, '_blank', 'noopener');
const api = (path, options) =>
  fetch(path, options).then(async (r) => {
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || 'Request failed');
    return data;
  });
const post = (path) => api(path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'});

const SORTS = [
  ['last_activity_at', 'Last activity'],
  ['started_at', 'Start time'],
  ['name', 'Name'],
  ['agent', 'AI agent'],
  ['folder', 'Working folder'],
  ['repo', 'Repository'],
];
const GROUPS = [
  ['attention', 'Attention level'],
  ['parent', 'Parent session'],
  ['none', 'None'],
  ['agent', 'AI agent'],
  ['folder', 'Working folder'],
  ['repo', 'Repository'],
  ['status', 'Status'],
];
const DIRECTIONS = [
  ['desc', 'Descending'],
  ['asc', 'Ascending'],
];

const asOptions = (pairs) => pairs.map(([value, label]) => ({value, label}));

function stored(key, allowed, fallback) {
  try {
    const v = localStorage.getItem('devbox.cards.' + key);
    return allowed.includes(v) ? v : fallback;
  } catch {
    return fallback;
  }
}
function remember(key, value) {
  try {
    localStorage.setItem('devbox.cards.' + key, value);
  } catch {}
}

// The folded level groups, kept per browser; Idle starts folded.
function storedFolds() {
  try {
    const v = JSON.parse(localStorage.getItem('devbox.cards.folded'));
    if (Array.isArray(v)) return v.filter((l) => A.LEVELS.includes(l));
  } catch {}
  return ['idle'];
}

// Matches the density breakpoint in boot.js: a phone gets rows instead of a card grid.
function usePhone() {
  const query = '(max-width: 700px)';
  const [phone, setPhone] = useState(matchMedia(query).matches);
  useEffect(() => {
    const m = matchMedia(query);
    const on = () => setPhone(m.matches);
    m.addEventListener('change', on);
    return () => m.removeEventListener('change', on);
  }, []);
  return phone;
}

// The ⋯ menu every card and row carries; Report and Adopt are the home page's own entries.
function SessionMenu({s, sessions, refresh, report, kill}) {
  const extra = [
    s.kind !== 'shell' && {
      id: 'adopt',
      icon: 'handoff',
      label: S.parentOf(s) ? 'Move…' : 'Adopt…',
      run: () => joinPm(s.name, refresh).catch((e) => report(e.message)),
    },
    {id: 'report', icon: 'flag', label: 'Report a problem', run: () => openReport({session: s.name})},
  ].filter(Boolean);
  return html`
    <${SessionActions}
      session=${s}
      sessions=${sessions}
      extra=${extra}
      urls=${{terminal: `/s/${s.uid}/`}}
      hide=${s.uid ? [] : ['terminal']}
      onChanged=${refresh}
      onKill=${kill}
      onError=${report}
    />
  `;
}

// A PM's roll-up, or how many sessions are below any other session.
function BelowBadge({s, sessions}) {
  if (s.rollup)
    return html`
      <${RollupBadge} rollup=${s.rollup} />
    `;
  const kids = S.summary(sessions, s.name);
  if (!kids.total) return null;
  return html`
    <${Badge} title="Direct children, with the state of every session below this one">
      ${kids.children} ${kids.children === 1 ? 'child' : 'children'}
    <//>
  `;
}

// What the card has no slot for: unread messages, an ended parent, children (a PM's roll-up) and a disconnect.
function CardNotes({s, sessions}) {
  return html`
    ${
      S.parentEnded(sessions, s) &&
      html`
        <${Badge} title=${'Its parent session ' + S.parentOf(s) + ' has ended'}>parent ended<//>
      `
    }
    ${
      s.unread > 0 &&
      html`
        <${Badge} icon="message" title="Unread devbox messages (devbox-msg inbox)">${s.unread}<//>
      `
    }
    <${BelowBadge} s=${s} sessions=${sessions} />
    ${
      s.connection !== 'connected' &&
      html`
        <${Badge} tone="bad">${s.connection}<//>
      `
    }
  `;
}

// The one action that fits the reason: Answer and Open open the session, Review PR and Open checks open
// GitHub, Nudge and Tell PM send a message. A sent message says so until the next refresh.
function PrimaryAction({c, refresh, report}) {
  const [busy, setBusy] = useState(false);
  const action = c.attention && A.primaryAction(c.attention, {prs: c.prs, pm: c.pm});
  if (!action) return null;
  const run = async () => {
    if (action.href) return open(action.href);
    if (action.id === 'answer' || action.id === 'open') return open(viewUrl(c.name));
    setBusy(true);
    try {
      await attentionCommand(action.id, c, {pm: c.pm});
      refresh();
    } catch (e) {
      report(attentionError(e));
    } finally {
      setBusy(false);
    }
  };
  return html`
    <${Button} size="sm" variant=${action.primary ? 'primary' : undefined} loading=${busy} onClick=${run}>
      ${action.label}
    <//>
  `;
}

function CardActions({s, c, sessions, menu}) {
  return html`
    <${CardNotes} s=${s} sessions=${sessions} />
    <${PrimaryAction} c=${c} refresh=${menu.refresh} report=${menu.report} />
    <${SessionMenu} s=${s} sessions=${sessions} ...${menu} />
  `;
}

function SessionCard({s, sessions, menu}) {
  const Card = registry.get('session-card');
  const c = H.cardSession(s, sessions);
  const actions = html`
    <${CardActions} s=${s} c=${c} sessions=${sessions} menu=${menu} />
  `;
  return html`
    <div class="home-card" onClick=${openUnlessControl(s.name)}>
      <${Card} session=${c} actions=${actions} />
    </div>
  `;
}

function Cards({items, sessions, menu}) {
  return html`
    <div class="home-grid">
      ${items.map(
        (s) => html`
          <${SessionCard} key=${s.name} s=${s} sessions=${sessions} menu=${menu} />
        `,
      )}
    </div>
  `;
}

// A PR pill, linked to the PR when it has a URL; a tap on the link does not also open the session.
function PRPill({pr}) {
  const Pill = registry.get('pr-badge');
  const pill = html`
    <${Pill} pr=${pr} />
  `;
  if (!pr.url) return pill;
  return html`
    <a class="home-pr" href=${pr.url} target="_blank" rel="noopener noreferrer" onClick=${(e) => e.stopPropagation()}>
      ${pill}
    </a>
  `;
}

// A click anywhere on a card opens the session, except on its own links, buttons, menu and track
// segments (a tap there shows the segment's tip).
const openUnlessControl = (name) => (e) => {
  if (!e.target.closest('a, button, input, select, textarea, .dx-tip, [role=menu], [role=menuitem], [role=dialog]'))
    open(viewUrl(name));
};

// What a row says about a session with no attention block: open needs, stuck, todo progress and blocked items.
function OldBadges({c}) {
  const todo =
    c.todo &&
    html`
      <span class="mono">${c.todo[0]}/${c.todo[1]}</span>
    `;
  const blocked =
    c.blocked &&
    html`
      <${Badge} tone="bad" icon="alert">${c.blocked === true ? 1 : c.blocked} blocked<//>
    `;
  return html`
    ${
      c.needs &&
      html`
        <${Badge} tone="waiting" icon="flag">${c.needs}<//>
      `
    }
    <${StuckBadge} stuck=${c.stuck} />
    ${todo}${blocked}
  `;
}

// The row's second line: name, work item, the reason (or the old badges), its notes and PRs.
function RowMeta({s, c, sessions}) {
  const Reason = registry.get('attention-reason');
  const reason = html`
    <${Reason} att=${A.attentionOf(s)} todo=${c.todo} prs=${c.prs} />
  `;
  const badges = html`
    <${OldBadges} c=${c} />
  `;
  return html`
    <span class="mono">${c.name}</span>
    ${
      c.wi &&
      html`
        <${WorkItem} wi=${c.wi} />
      `
    }
    ${c.attention ? reason : badges}
    <${ContextBadge} context=${c.context} />
    <${CardNotes} s=${s} sessions=${sessions} />
    ${c.prs.map(
      (pr) => html`
        <${PRPill} key=${pr.repo + pr.n} pr=${pr} />
      `,
    )}
  `;
}

// A phone row: the level's dot, the title and the second line. A seen session is dimmed.
function SessionRow({s, sessions, menu}) {
  const c = H.cardSession(s, sessions);
  const att = A.attentionOf(s);
  const lead = html`
    <${Dot} tone=${A.levelTone(att.level) || 'quiet'} pulse=${att.level === 'needs'} />
    <span class="dx-sr">${A.LEVEL_LABEL[att.level]}</span>
  `;
  const title = html`
    <b>${c.title || c.name}</b>
  `;
  const meta = html`
    <${RowMeta} s=${s} c=${c} sessions=${sessions} />
  `;
  const trail = html`
    <${Time} t=${c.age} />
    <${PrimaryAction} c=${c} refresh=${menu.refresh} report=${menu.report} />
    <${SessionMenu} s=${s} sessions=${sessions} ...${menu} />
  `;
  return html`
    <${Row}
      onClick=${openUnlessControl(s.name)}
      quiet=${!!att.seen_at}
      lead=${lead}
      title=${title}
      meta=${meta}
      trail=${trail}
    />
  `;
}

function Rows({items, sessions, menu}) {
  return html`
    <${List}>
      ${items.map(
        (s) => html`
          <${SessionRow} key=${s.name} s=${s} sessions=${sessions} menu=${menu} />
        `,
      )}
    <//>
  `;
}

function groupTitle(group, how, items) {
  if (how !== 'parent') return `${group || 'Sessions'} · ${items.length}`;
  if (!group) return `Sessions · ${items.length}`;
  const states = S.aggregate(items);
  return `Children of ${group} · ${items.length}${states ? ' — ' + states : ''}`;
}

// One level's group: its header folds it, and a folded group draws no cards. Phones get the cards too,
// one per line: the reason, the track and the action need a card's width.
function LevelGroup({level, items, sessions, menu, folds}) {
  const folded = folds.has(level);
  return html`
    <section class="home-level">
      <${LevelHeader} level=${level} count=${items.length} folded=${folded} onToggle=${() => folds.toggle(level)} />
      ${
        !folded &&
        html`
          <${Cards} items=${items} sessions=${sessions} menu=${menu} />
        `
      }
    </section>
  `;
}

// Any other group: a section of rows on a phone, else a heading over a grid of cards.
function PlainGroup({title, phone, ...list}) {
  if (phone)
    return html`
      <${Section} title=${title} heading=${2}><${Rows} ...${list} /><//>
    `;
  return html`
    <section>
      <h2 class="home-ghead">${title}</h2>
      <${Cards} ...${list} />
    </section>
  `;
}

function Groups({groups, how, sessions, phone, menu, folds}) {
  const levelGroup = ([level, items]) => html`
    <${LevelGroup} key=${level} level=${level} items=${items} sessions=${sessions} menu=${menu} folds=${folds} />
  `;
  const plainGroup = ([group, items]) => html`
    <${PlainGroup}
      key=${group}
      title=${groupTitle(group, how, items)}
      phone=${phone}
      items=${items}
      sessions=${sessions}
      menu=${menu}
    />
  `;
  return groups.map(how === 'attention' ? levelGroup : plainGroup);
}

function arrange(sessions, view) {
  const shown = sessions.filter((s) => H.matches(s, view.filter));
  if (view.group === 'attention') return A.group(shown);
  const groups = S.arrange(shown, view.sort, view.direction, view.group);
  const oneFamily = view.group === 'parent' && groups.length < 2;
  return oneFamily ? groups.map(([, items]) => ['', items]) : groups;
}

// The view after KEY changes to VALUE. A new sort starts in the order that suits it: times newest first.
function changedView(view, key, value) {
  const next = {...view, [key]: value};
  if (key === 'sort') next.direction = ['started_at', 'last_activity_at'].includes(value) ? 'desc' : 'asc';
  return next;
}

function ViewControls({view, set}) {
  const change = (key) => (value) => {
    const next = changedView(view, key, value);
    for (const k of ['sort', 'direction', 'group']) remember(k, next[k]);
    set(next);
  };
  const picker = (id, label, pairs) => html`
    <${Field} key=${id} id=${id} label=${label}>
      <${Select} id=${id} value=${view[id]} options=${asOptions(pairs)} onChange=${change(id)} />
    <//>
  `;
  const pickers = [picker('group', 'Group by', GROUPS)];
  // By attention level, the oldest attention comes first and the sort does not apply.
  if (view.group !== 'attention')
    pickers.unshift(picker('sort', 'Sort by', SORTS), picker('direction', 'Order', DIRECTIONS));
  return html`
    <div class="home-controls">${pickers}</div>
  `;
}

// The OpenBao sign-in. The token stays on the server: the browser only sees the sign-in URL and a status.
function baoText(s) {
  if (s.error) return s.error;
  if (!s.logged_in) return 'Not logged in';
  const who = s.display_name ? ' as ' + s.display_name : '';
  const minutes = Math.max(1, Math.round(s.expires_in / 60));
  return 'Logged in' + who + (s.expires_in ? `, expires in ${minutes} min` : '');
}

// Point the TAB opened for the sign-in at URL, or this page when the browser blocked the tab.
function sendTo(tab, url) {
  if (!tab) {
    location.href = url;
    return;
  }
  tab.opener = null;
  tab.location = url;
}

function BaoLogin() {
  const [status, setStatus] = useState('');
  const [busy, setBusy] = useState(false);
  const check = () =>
    api('/api/bao')
      .then((s) => setStatus(baoText(s)))
      .catch(() => setStatus(C.baoLabel + ' status unavailable'));
  usePoll(check, 60000);
  const login = async () => {
    // Open the tab inside the click so popup blockers allow it, then point it at the sign-in URL.
    const tab = window.open('', '_blank');
    setBusy(true);
    setStatus('Starting login…');
    try {
      const d = await post('/api/bao/login');
      sendTo(tab, d.auth_url);
      setStatus('Finish signing in in the new tab (valid for 5 min).');
    } catch (e) {
      if (tab) tab.close();
      setStatus(e.message);
    } finally {
      setBusy(false);
    }
  };
  return html`
    <div class="home-bao">
      <${Button} loading=${busy} onClick=${login}>Log in to ${C.baoLabel}<//>
      <span class="home-status" aria-live="polite">${status}</span>
    </div>
  `;
}

// The folded levels as a set with toggle(level), remembered per browser.
function useFolds() {
  const [folded, setFolded] = useState(storedFolds);
  const set = new Set(folded);
  set.toggle = (level) => {
    const next = folded.includes(level) ? folded.filter((l) => l !== level) : [...folded, level];
    remember('folded', JSON.stringify(next));
    setFolded(next);
  };
  return set;
}

function useSessions() {
  const [state, setState] = useState({sessions: null, error: ''});
  // Every entry point (poll, kill, reconnect, retry) shares one counter, so an older answer never lands after a
  // newer one.
  const latest = useRef(0);
  const refresh = () => {
    const mine = ++latest.current;
    return api('/api/sessions')
      .then((data) => {
        if (!Array.isArray(data)) throw new Error('Unable to load sessions');
        if (mine === latest.current) setState({sessions: data, error: ''});
      })
      .catch((e) => {
        if (mine === latest.current) setState((s) => ({...s, error: 'Could not refresh sessions: ' + e.message}));
      });
  };
  usePoll(refresh, 5000);
  return [state, refresh];
}

function NoSessions({filter}) {
  if (filter)
    return html`
      <${Empty} big title="No session matches." hint="Try a title, issue or repository." />
    `;
  return html`
    <${Empty} big title="No registered sessions" hint="New session starts one." />
  `;
}

function Body({state, view, phone, menu, folds}) {
  const retry =
    state.error &&
    html`
      <${ErrorRetry} text=${state.error} onRetry=${menu.refresh} />
    `;
  if (state.sessions === null)
    return (
      retry ||
      html`
        <${Loading} />
      `
    );
  const groups = arrange(state.sessions, view);
  if (!groups.length)
    return html`
      ${retry}
      <${NoSessions} filter=${view.filter} />
    `;
  return html`
    ${retry}
    <${Groups}
      groups=${groups}
      how=${view.group}
      sessions=${state.sessions}
      phone=${phone}
      menu=${menu}
      folds=${folds}
    />
  `;
}

const keys = (pairs) => pairs.map(([key]) => key);

// The view this browser last used, with no filter.
const storedView = () => ({
  filter: '',
  sort: stored('sort', keys(SORTS), 'last_activity_at'),
  direction: stored('direction', keys(DIRECTIONS), 'desc'),
  group: stored('group', keys(GROUPS), 'attention'),
});

const showView = (name) => {
  if (name === 'Graph') location.href = '/graph';
};

function HomeBar({needing, filter, onFilter, onNew}) {
  const crumb = html`
    <b>Sessions</b>
    ${
      needing > 0 &&
      html`
        <${Badge} tone="waiting" icon="flag">${needing} need you<//>
      `
    }
  `;
  return html`
    <${TopBar} crumb=${crumb}>
      <span class="tgrp">
        <${Seg} size="sm" label="View" options=${['List', 'Graph']} value="List" onChange=${showView} />
        <${Input}
          id="home-filter"
          label="Filter sessions"
          placeholder="Filter by title, issue or repo"
          value=${filter}
          onInput=${onFilter}
        />
        <${PageActions} onNew=${onNew} />
      </span>
    <//>
  `;
}

// The line that says how many sessions there are; empty for none, since the page says so itself.
function countText(sessions) {
  if (!sessions) return 'Loading sessions…';
  return sessions.length ? sessions.length + ' sessions' : '';
}

function Home() {
  const [state, refresh] = useSessions();
  const phone = usePhone();
  const [view, setView] = useState(storedView);
  const folds = useFolds();
  const [creating, setCreating] = useState(false);
  const [problem, setProblem] = useState('');
  const [killing, setKilling] = useState(null);
  const sessions = state.sessions || [];
  const menu = {refresh, report: setProblem, kill: setKilling};
  const killed = () => {
    setKilling(null);
    refresh();
  };
  const created = () => {
    setCreating(false);
    refresh();
  };
  return html`
    <${HomeBar}
      needing=${A.needsCount(sessions)}
      filter=${view.filter}
      onFilter=${(filter) => setView({...view, filter})}
      onNew=${() => setCreating(true)}
    />
    <main class="home">
      ${
        C.bao &&
        html`
          <${BaoLogin} />
        `
      }
      <${ViewControls} view=${view} set=${setView} />
      ${
        problem &&
        html`
          <${Empty} err title=${problem} />
        `
      }
      <p class="home-count" aria-live="polite">${countText(state.sessions)}</p>
      <${Body} state=${state} view=${view} phone=${phone} menu=${menu} folds=${folds} />
    </main>
    ${
      killing &&
      html`
        <${KillDialog} session=${killing} sessions=${sessions} onClose=${() => setKilling(null)} onKilled=${killed} />
      `
    }
    ${
      creating &&
      html`
        <${NewSessionModal} onClose=${() => setCreating(false)} onCreated=${created} />
      `
    }
  `;
}

render(
  html`
    <${Home} />
  `,
  document.getElementById('home'),
);
mountUpdateBanner(document.getElementById('update'));
mountChrome();
