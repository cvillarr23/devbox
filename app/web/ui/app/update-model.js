// The "devbox vX.Y.Z is available" banner, the pure part: what GET /api/updates says to show, and
// whether "Later" hides it. update-banner.js renders it on the home page and under Settings > Updates.
const safeUrl = (u) => (typeof u === 'string' && /^https:\/\//i.test(u) ? u : '');
export const DISMISSED = 'devbox.update.dismissed';
const QUIET = 7 * 24 * 3600 * 1000; // how long "Later" also covers newer patches of that minor

const minor = (v) => String(v).split('.').slice(0, 2).join('.');

// True when the "Later" record STORED hides VERSION at NOW. Every merge ships a patch release,
// so "Later" on X.Y.Z keeps later X.Y patches quiet for a week; a new minor, or any release once
// the week is over, shows again. A record from before this is a bare version and hides only it.
export function dismissedFor(stored, version, now) {
  if (!stored || !version) return false;
  let rec;
  try {
    rec = JSON.parse(stored);
  } catch (e) {
    rec = null;
  }
  if (!rec || typeof rec !== 'object') return stored === version;
  if (rec.version === version) return true;
  return minor(rec.version) === minor(version) && now - Number(rec.at) < QUIET;
}

// What "Later" stores for VERSION at NOW.
export const laterRecord = (version, now) => JSON.stringify({version, at: now});

// The command groups a Docker install chooses from; native and Kubernetes have one or none.
export function commandGroups(how) {
  if (!how) return [];
  const groups = [
    ['', how.commands],
    ['Work profile (Docker Desktop), from ~/devbox-work', how.work_profile],
    ['From a checkout', how.checkout],
  ];
  return groups.filter(([, commands]) => commands && commands.length).map(([label, commands]) => ({label, commands}));
}

// A failed or rolled-back update stays shown until a later one succeeds.
function outcome(r) {
  if (!r || typeof r !== 'object') return '';
  if (r.state === 'rolled_back')
    return `The update to ${r.to} did not start, so devbox went back to ${r.from}: ${r.error}`;
  if (r.state === 'failed') return `The update to ${r.to} failed: ${r.error}`;
  return '';
}

export function describe(s) {
  if (!s || typeof s !== 'object') return null;
  const result = outcome(s.last_result);
  if (s.running)
    return {
      version: '',
      title: 'Updating devbox…',
      detail: 'devbox restarts when the new release is in place; this page reconnects.',
      notes: '',
      url: '',
      groups: [],
      warning: '',
      result: '',
      canUpdate: false,
    };
  if (!s.available || !s.latest) {
    return result
      ? {
          version: '',
          title: 'devbox update',
          detail: '',
          notes: '',
          url: '',
          groups: [],
          warning: '',
          result,
          canUpdate: false,
        }
      : null;
  }
  const how = s.instructions || {};
  return {
    version: s.latest.version,
    result,
    canUpdate: s.kind === 'native',
    verified: !!s.latest.verified,
    safe: s.safe && !s.safe.ok ? s.safe.reason : '',
    title: `devbox v${s.latest.version} is available`,
    detail: `This is v${s.current}. ${how.text || ''}`.trim(),
    notes: typeof s.latest.notes === 'string' ? s.latest.notes : '',
    url: safeUrl(s.latest.url),
    groups: s.kind === 'native' ? [] : commandGroups(how),
    warning:
      s.kind === 'native' && !s.latest.verified
        ? 'This release has no signed checksums, so it is never installed automatically.'
        : '',
  };
}

// POST /api/updates/apply with EXTRA, as the status line to show and, when the server asks again
// (a busy moment, an unverified release), the button that retries: {text, retry: {label, extra} | null}.
export async function applyUpdate(extra = {}, doFetch = (...a) => fetch(...a)) {
  try {
    const r = await doFetch('/api/updates/apply', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(extra),
    });
    const body = await r.json().catch(() => ({}));
    if (r.status === 409 && body.error === 'busy')
      return {text: `Not now: ${body.reason}.`, retry: {label: 'Update anyway', extra: {...extra, force: true}}};
    if (r.status === 409 && body.error === 'unverified')
      return {
        text: 'This release has no signed checksums.',
        retry: {label: 'Install it unverified', extra: {...extra, unverified: true}},
      };
    if (!r.ok) throw new Error(body.error || `HTTP ${r.status}`);
    return {text: 'Updating; devbox restarts in a moment and this page reconnects.', retry: null};
  } catch (e) {
    return {text: `Could not start the update: ${e.message}`, retry: null};
  }
}
