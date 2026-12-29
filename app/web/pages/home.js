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
  Icon,
  Menu,
  Modal,
  Overlay,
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
    const m = matchMedia(query),
      on = () => setPhone(m.matches);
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
      urls=${{terminal: `/s/${s.port - C.portStart}/`}}
      onChanged=${refresh}
      onKill=${kill}
      onError=${report}
    />
  `;
}

// What the card has no slot for: unread messages, an ended parent, children (a PM's roll-up) and a disconnect.
function CardNotes({s, sessions}) {
  const kids = S.summary(sessions, s.name);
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
    ${
      s.rollup
        ? html`
            <${RollupBadge} rollup=${s.rollup} />
          `
        : kids.total > 0 &&
          html`
            <${Badge} title=${'Direct children, with the state of every session below this one'}>
              ${kids.children} ${kids.children === 1 ? 'child' : 'children'}
            <//>
          `
    }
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

function Cards({items, sessions, menu}) {
  const Card = registry.get('session-card');
  return html`
    <div class="home-grid">
      ${items.map((s) => {
        const c = H.cardSession(s, sessions);
        return html`
          <div class="home-card" key=${s.name} onClick=${openUnlessControl(s.name)}>
            <${Card}
              session=${c}
              actions=${html`
                <${CardActions} s=${s} c=${c} sessions=${sessions} menu=${menu} />
              `}
            />
          </div>
        `;
      })}
    </div>
  `;
}

// A PR pill that links to the PR; a tap on it does not also open the session.
function PRLink({pr}) {
  const Badge = registry.get('pr-badge');
  return html`
    <a class="home-pr" href=${pr.url} target="_blank" rel="noopener noreferrer" onClick=${(e) => e.stopPropagation()}>
      <${Badge} pr=${pr} />
    </a>
  `;
}

// A click anywhere on a card opens the session, except on its own links, buttons, menu and track
// segments (a tap there shows the segment's tip).
const openUnlessControl = (name) => (e) => {
  if (!e.target.closest('a, button, input, select, textarea, .dx-tip, [role=menu], [role=menuitem], [role=dialog]'))
    open(viewUrl(name));
};

// A phone row: the level's dot, the title, then name, work item and the reason (or, for a session with
// no attention block, the old badges), its notes and PRs. A seen session is dimmed.
function SessionRow({s, sessions, menu}) {
  const c = H.cardSession(s, sessions);
  const att = A.attentionOf(s);
  const Reason = registry.get('attention-reason');
  const details = c.attention
    ? html`
        <${Reason} att=${att} todo=${c.todo} prs=${c.prs} />
      `
    : html`
        ${
          c.needs &&
          html`
            <${Badge} tone="waiting" icon="flag">${c.needs}<//>
          `
        }
        <${StuckBadge} stuck=${c.stuck} />
        ${
          c.todo &&
          html`
            <span class="mono">${c.todo[0]}/${c.todo[1]}</span>
          `
        }${
          c.blocked &&
          html`
            <${Badge} tone="bad" icon="alert">${c.blocked === true ? 1 : c.blocked} blocked<//>
          `
        }
      `;
  return html`
    <${Row}
      onClick=${openUnlessControl(s.name)}
      quiet=${!!att.seen_at}
      lead=${html`
        <${Dot} tone=${A.levelTone(att.level) || 'quiet'} pulse=${att.level === 'needs'} />
        <span class="dx-sr">${A.LEVEL_LABEL[att.level]}</span>
      `}
      title=${html`
        <b>${c.title || c.name}</b>
      `}
      meta=${html`
        <span class="mono">${c.name}</span>
        ${
          c.wi &&
          html`
            <${WorkItem} wi=${c.wi} />
          `
        }${details}
        <${ContextBadge} context=${c.context} />
        <${CardNotes} s=${s} sessions=${sessions} />
        ${c.prs.map((pr) =>
          pr.url
            ? html`
                <${PRLink} key=${pr.repo + pr.n} pr=${pr} />
              `
            : html`
                <${registry.get('pr-badge')} key=${pr.repo + pr.n} pr=${pr} />
              `,
        )}
      `}
      trail=${html`
        <${Time} t=${c.age} />
        <${PrimaryAction} c=${c} refresh=${menu.refresh} report=${menu.report} />
        <${SessionMenu} s=${s} sessions=${sessions} ...${menu} />
      `}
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

function groupTitle(group, how, count, items) {
  if (how === 'parent')
    return (
      (group ? 'Children of ' + group : 'Sessions') +
      ' · ' +
      count +
      (group && S.aggregate(items) ? ' — ' + S.aggregate(items) : '')
    );
  return (group || 'Sessions') + ' · ' + count;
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

function Groups({groups, how, sessions, phone, menu, folds}) {
  const Body = phone ? Rows : Cards;
  if (how === 'attention')
    return groups.map(
      ([level, items]) => html`
        <${LevelGroup} key=${level} level=${level} items=${items} sessions=${sessions} menu=${menu} folds=${folds} />
      `,
    );
  return groups.map(([group, items]) => {
    const title = groupTitle(group, how, items.length, items);
    return phone
      ? html`
          <${Section} key=${group} title=${title} heading=${2}>
            <${Body} items=${items} sessions=${sessions} menu=${menu} />
          <//>
        `
      : html`
          <section key=${group}>
            <h2 class="home-ghead">${title}</h2>
            <${Body} items=${items} sessions=${sessions} menu=${menu} />
          </section>
        `;
  });
}

function arrange(sessions, view) {
  const shown = sessions.filter((s) => H.matches(s, view.filter));
  if (view.group === 'attention') return A.group(shown);
  const groups = S.arrange(shown, view.sort, view.direction, view.group);
  return view.group === 'parent' && groups.length < 2 ? groups.map(([, items]) => ['', items]) : groups;
}

function ViewControls({view, set}) {
  const change = (key) => (value) => {
    const next = {...view, [key]: value};
    if (key === 'sort') next.direction = ['started_at', 'last_activity_at'].includes(value) ? 'desc' : 'asc';
    for (const k of ['sort', 'direction', 'group']) remember(k, next[k]);
    set(next);
  };
  // By attention level, the oldest attention comes first and the sort does not apply.
  const sorted = view.group !== 'attention';
  return html`
    <div class="home-controls">
      ${
        sorted &&
        html`
          <${Field} id="sort" label="Sort by">
            <${Select} id="sort" value=${view.sort} options=${asOptions(SORTS)} onChange=${change('sort')} />
          <//>
          <${Field} id="direction" label="Order">
            <${Select}
              id="direction"
              value=${view.direction}
              options=${asOptions([
                ['desc', 'Descending'],
                ['asc', 'Ascending'],
              ])}
              onChange=${change('direction')}
            />
          <//>
        `
      }
      <${Field} id="group" label="Group by">
        <${Select} id="group" value=${view.group} options=${asOptions(GROUPS)} onChange=${change('group')} />
      <//>
    </div>
  `;
}

// The OpenBao sign-in. The token stays on the server: the browser only sees the sign-in URL and a status.
function baoText(s) {
  if (s.error) return s.error;
  if (!s.logged_in) return 'Not logged in';
  return (
    'Logged in' +
    (s.display_name ? ' as ' + s.display_name : '') +
    (s.expires_in ? ', expires in ' + Math.max(1, Math.round(s.expires_in / 60)) + ' min' : '')
  );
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
      if (tab) {
        tab.opener = null;
        tab.location = d.auth_url;
      } else location.href = d.auth_url;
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
  // Every entry point (poll, kill, reconnect, retry) shares one counter, so an older answer never lands after a newer one.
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

function Body({state, groups, view, phone, menu, refresh, folds}) {
  if (state.sessions === null)
    return state.error
      ? html`
          <${ErrorRetry} text=${state.error} onRetry=${refresh} />
        `
      : html`
          <${Loading} />
        `;
  return html`
    ${
      state.error &&
      html`
        <${ErrorRetry} text=${state.error} onRetry=${refresh} />
      `
    }
    ${
      groups.length
        ? html`
            <${Groups}
              groups=${groups}
              how=${view.group}
              sessions=${state.sessions}
              phone=${phone}
              menu=${menu}
              folds=${folds}
            />
          `
        : html`
            <${Empty}
              big
              title=${view.filter ? 'No session matches.' : 'No registered sessions'}
              hint=${view.filter ? 'Try a title, issue or repository.' : 'New session starts one.'}
            />
          `
    }
  `;
}

function Home() {
  const [state, refresh] = useSessions();
  const phone = usePhone();
  const [view, setView] = useState({
    filter: '',
    sort: stored(
      'sort',
      SORTS.map((o) => o[0]),
      'last_activity_at',
    ),
    direction: stored('direction', ['asc', 'desc'], 'desc'),
    group: stored(
      'group',
      GROUPS.map((o) => o[0]),
      'attention',
    ),
  });
  const folds = useFolds();
  const [creating, setCreating] = useState(false);
  const sessions = state.sessions || [];
  const needing = A.needsCount(sessions);
  const [problem, setProblem] = useState('');
  const [killing, setKilling] = useState(null);
  const menu = {refresh, report: setProblem, kill: setKilling};
  return html`
    <${TopBar}
      crumb=${html`
        <b>Sessions</b>
        ${
          needing > 0 &&
          html`
            <${Badge} tone="waiting" icon="flag">${needing} need you<//>
          `
        }
      `}
    >
      <span class="tgrp">
        <${Seg}
          size="sm"
          label="View"
          options=${['List', 'Graph']}
          value="List"
          onChange=${(v) => {
            if (v === 'Graph') location.href = '/graph';
          }}
        />
        <${Input}
          id="home-filter"
          label="Filter sessions"
          placeholder="Filter by title, issue or repo"
          value=${view.filter}
          onInput=${(filter) => setView({...view, filter})}
        />
        <${PageActions} onNew=${() => setCreating(true)} />
      </span>
    <//>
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
      <p class="home-count" aria-live="polite">
        ${state.sessions ? (sessions.length ? sessions.length + ' sessions' : '') : 'Loading sessions…'}
      </p>
      <${Body}
        state=${state}
        groups=${arrange(sessions, view)}
        view=${view}
        phone=${phone}
        menu=${menu}
        refresh=${refresh}
        folds=${folds}
      />
    </main>
    ${
      killing &&
      html`
        <${KillDialog}
          session=${killing}
          sessions=${sessions}
          onClose=${() => setKilling(null)}
          onKilled=${() => {
            setKilling(null);
            refresh();
          }}
        />
      `
    }
    ${
      creating &&
      html`
        <${NewSessionModal}
          onClose=${() => setCreating(false)}
          onCreated=${() => {
            setCreating(false);
            refresh();
          }}
        />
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
