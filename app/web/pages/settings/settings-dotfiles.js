// Settings > System > Dotfiles, the pure part: what the card shows for GET /api/dotfiles. The card itself is in
// settings-dotfiles-section.js.
(function (root) {
  const BADGES = {
    up_to_date: ['done', 'Up to date'],
    ahead: ['accent', 'Ahead'],
    behind: ['waiting', 'Behind'],
    diverged: ['bad', 'Diverged'],
    dirty: ['waiting', 'Uncommitted changes'],
    no_upstream: ['', 'No upstream'],
    unchecked: ['', 'Not checked yet'],
    error: ['bad', 'Can’t check'],
  };
  const TITLES = {sync: 'Last sync', install: 'Last installer run'};

  // {off} while no checkout is set, else {badge, text, files, more, checked, step, last, canSync, canInstall}.
  function view(state) {
    if (state.state === 'off') return {off: true};
    const [tone, label] = BADGES[state.state] || ['', state.state];
    const files = state.files || [];
    const running = state.running;
    return {
      off: false,
      badge: {tone, label: state.behind && state.state !== 'error' ? label + ', ' + state.behind + ' behind' : label},
      text: state.text,
      files,
      more: Math.max(0, (state.file_count || 0) - files.length),
      checked: state.checked_at ? 'Last checked ' + when(state.checked_at) : '',
      step: running ? (running.kind === 'sync' ? 'Syncing: ' : 'Installer: ') + running.step + '…' : '',
      last: running ? null : lastRun(state),
      canSync: !running && !(state.ahead && state.behind) && state.state !== 'no_upstream',
      canInstall: !running && !!state.installer_path,
    };
  }

  // How the last job ended: {text, err, changed, files, output}. FILES are local edits that were in the way.
  function lastRun(state) {
    const last = state.last;
    if (!last) return null;
    const retry = state.needs_installer ? ' The next sync runs the installer again.' : '';
    return {
      text: (TITLES[last.kind] || 'Last run') + ', ' + when(last.at) + ': ' + last.message + retry,
      err: last.outcome !== 'ok',
      changed: last.pulled ? last.changed : [],
      files: last.files || [],
      output: (last.installer && last.installer.output) || '',
    };
  }

  // The question before a job, since both run code from the checkout.
  function question(kind, state) {
    const runs = state.installer_path
      ? 'runs ' + state.installer_path + ' from it as the user the gateway runs as'
      : 'runs no installer, as none is set';
    return kind === 'sync'
      ? {
          title: 'Sync ' + state.path + '?',
          text:
            'devbox fetches and fast-forwards this checkout. If that brings in commits, or the installer has not ' +
            'finished since the last pull, it then ' +
            runs +
            '. A pull that would touch a file you edited stops and changes nothing.',
          confirm: 'Sync',
        }
      : {
          title: 'Run the installer in ' + state.path + '?',
          text: 'This ' + runs + '. It pulls nothing first.',
          confirm: 'Run installer',
        };
  }

  const when = (seconds) => new Date(seconds * 1000).toLocaleString([], {dateStyle: 'medium', timeStyle: 'short'});

  const api = {view, question};
  if (typeof module !== 'undefined') module.exports = api;
  else root.devboxSettingsDotfiles = api;
})(typeof window === 'undefined' ? globalThis : window);
