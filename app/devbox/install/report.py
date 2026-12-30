"""`devbox report`: a redacted, fixed-layout diagnostics report and the prefilled GitHub issue URL for it.

Nothing here sends anything: the user reads the text, then their own browser submits the issue.
Every rendered byte goes through `redact` last, so a section builder that forgets a rule cannot leak.
"""
import os
import platform
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

from devbox.store import devbox_store
from devbox.store import events
from devbox.install import release
from devbox.redact import redact

REPO = 'cvillarr23/devbox'
TEMPLATE = 'bug_report.yml'
URL_CAP = 7500  # GitHub rejects issue URLs past about 8 KB
MAX_LINES = 150
SECTIONS = ('version', 'doctor', 'environment', 'sessions', 'errors')
TITLES = {'version': 'devbox', 'doctor': 'doctor', 'environment': 'environment', 'sessions': 'sessions',
          'errors': 'recent errors'}
INSTALL_TYPES = ('Native Mac', 'Docker Desktop', 'Docker (Linux host)', 'Kubernetes', 'ssh target')
SESSION_LINES = 30
ERROR_LINES = 20
ERROR_TEXT = 200
CREDENTIAL_FILES = ('~/.claude/.credentials.json', '~/.claude.json', '~/.codex/auth.json', '~/.config/gh/hosts.yml',
                    '~/.vault-token')
NETWORK_VARS = ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY', 'SSL_CERT_FILE', 'NODE_EXTRA_CA_CERTS',
                'REQUESTS_CA_BUNDLE', 'CURL_CA_BUNDLE')
FAILURE_MARKS = ('FAIL', 'missing')


def install_type():
    """One of INSTALL_TYPES, from the environment this process runs in."""
    if os.environ.get('DEVBOX_NATIVE') == '1':
        return 'Native Mac'
    if os.environ.get('DEVBOX_REMOTE') == '1':
        return 'ssh target'
    if os.environ.get('KUBERNETES_SERVICE_HOST'):
        return 'Kubernetes'
    return 'Docker Desktop' if platform.machine() == 'arm64' or sys.platform == 'darwin' else 'Docker (Linux host)'


def _present(name):
    return 'present' if Path(name).expanduser().exists() else 'absent'


def version_section(doctor):
    return [f'devbox {release.version()}',
            f"image {os.environ.get('DEVBOX_IMAGE') or 'unknown'}",
            f"digest {os.environ.get('DEVBOX_IMAGE_DIGEST') or 'unknown'}",
            f"protocol {release.PROTOCOL} features {' '.join(release.FEATURES)}",
            f'install type {install_type()}',
            f"server {'reachable' if doctor['reachable'] else 'unreachable'}"]


def _tool_line(name, tool):
    state = 'missing' if not tool.get('available') else 'ok' if tool.get('ok') else 'FAIL'
    return f"{name} {state} {tool.get('version', '')}".rstrip()


def doctor_section(doctor):
    data = doctor['data']
    platform_info = data['platform']
    confinement = ' '.join(f'{k} {v}' for k, v in data['confinement'].items())
    lines = [f"platform {platform_info['system']} {platform_info['machine']}", f'confinement {confinement}',
             f"codex sandbox {'supported' if data['sandbox']['supported'] else 'unsupported'}"]
    lines += [_tool_line(name, tool) for name, tool in data['tools'].items()]
    lines += [f"{agent} hooks {'installed' if entry['hooks'] else 'missing'}"
              for agent, entry in data['agent_settings'].items()]
    lines += _pi_lines(data.get('pi'))
    lines += [f"{agent} login {'unknown' if not entry.get('checked') else 'yes' if entry.get('logged_in') else 'no'}"
              for agent, entry in (data.get('logins') or {}).items()]
    lines += [_github_line(channel, entry) for channel, entry in (data.get('github') or {}).items()]
    lines += _autocompact_lines(data.get('autocompact'))
    lines += [f'telemetry WARN {warning}' for warning in (data.get('telemetry') or {}).get('warnings', [])]
    return lines


def _pi_lines(pi):
    """Pi's diagnostics: version check, managed extension, provider readiness and process detection."""
    if not isinstance(pi, dict):
        return []
    lines = [f"pi {'ok' if pi.get('supported') else 'FAIL'} {pi.get('version', '')}".rstrip()]
    extension = pi.get('extension') or ''
    lines.append(f"pi extension {extension} v{pi.get('extension_version', '')}".strip())
    lines += [f"pi provider {entry.get('kind')} {'configured' if entry.get('configured') else 'no'}"
              for entry in pi.get('providers') or [] if isinstance(entry, dict)]
    lines.append(f"pi process detection {'ok' if pi.get('process_detection') else 'FAIL'}")
    return lines


def _autocompact_lines(autocompact):
    """The token count each role's new Claude sessions auto-compact at, 'off' for Claude's own window."""
    return [f"autocompact {role} {autocompact[role] or 'off'}" for role in ('worker', 'pm') if role in (autocompact or {})]


def _github_line(channel, entry):
    """How the gateway's reads of GitHub on CHANNEL last went."""
    return f"github {channel} ok" if entry.get('ok') else f"github {channel} FAIL {entry.get('kind')}: {entry.get('reason')}"


def environment_section(_doctor):
    workspace = os.environ.get('DEVBOX_WORKSPACE', '/workspace')
    lines = [f"auth mode {os.environ.get('DEVBOX_AUTH_MODE', 'token')}",
             f"projects mount {'writable' if os.access(workspace, os.W_OK) else 'read-only or absent'}"]
    lines += [f'{name} {_present(name)}' for name in CREDENTIAL_FILES]
    lines += [f"{name} {'set' if os.environ.get(name) else 'unset'}" for name in NETWORK_VARS]
    return lines


def session_aliases(names, real_names):
    """Map each session to `session-N` unless the user opted in to showing real names."""
    return {name: name if real_names else f'session-{i}' for i, name in enumerate(sorted(names), 1)}


def _session_entries(doctor, only=None):
    """(name, agents, connection) per session, or just session ONLY; the saved runtime state stands in
    for a server that is down."""
    if doctor['reachable']:
        entries = [(s['name'], ' '.join(sorted({a['agent'] or '?' for a in s['agents']})) or 'none',
                    s['connection']) for s in doctor['data'].get('sessions', [])]
    else:
        entries = [(name, 'unknown', 'unknown') for name in _saved_sessions()]
    return [e for e in entries if only in (None, e[0])]


def _saved_sessions():
    import json
    try:
        return sorted(json.loads((Path(devbox_store.state_dir()) / 'runtime.json').read_text()))
    except (OSError, ValueError):
        return []


def _agent_states(doctor, name):
    for session in doctor['data'].get('sessions', []):
        if session['name'] == name:
            return ' '.join(sorted({a['state'] or '?' for a in session['agents']})) or 'none'
    return 'unknown'


def sessions_section(doctor, real_names=False, only=None):
    entries = _session_entries(doctor, only)
    alias = session_aliases([e[0] for e in entries], real_names)
    lines = [f'{alias[name]} agent {agents} state {_agent_states(doctor, name)} connection {connection}'
             for name, agents, connection in entries]
    return _clip(lines or ['none'], SESSION_LINES)


def _clip(lines, limit):
    return lines if len(lines) <= limit else lines[:limit - 1] + [f'... {len(lines) - limit + 1} more']


def server_log_path():
    explicit = os.environ.get('DEVBOX_SERVER_LOG')
    if explicit:
        return Path(explicit)
    return Path.home() / 'Library/Logs/devbox/gateway.log' if os.environ.get('DEVBOX_NATIVE') == '1' else None


def _log_errors(limit):
    """Newest gateway log lines that look like failures; none when there is no log file."""
    path = server_log_path()
    try:
        lines = path.read_text(errors='replace').splitlines() if path else []
    except OSError:
        return []
    return [f'server {line.strip()}' for line in lines if _looks_like_failure(line)][-limit:]


def _looks_like_failure(line):
    return any(word in line for word in ('ERROR', 'Traceback', 'Exception'))


def _session_errors(name, alias, cutoff):
    """Failed or refused user actions recorded in a session's event log, newest last."""
    found = []
    for event in events.read(name, 'user_action', 0):
        result = str(event.get('result') or '')
        if event['at'] >= cutoff and result.startswith(('failed', 'refused')):
            when = time.strftime('%Y-%m-%d %H:%M', time.localtime(event['at']))
            found.append(f"{alias} {when} {event.get('action', '?')} {result}"[:ERROR_TEXT])
    return found


def errors_section(doctor, since=None, real_names=False, only=None):
    cutoff = time.time() - since if since else 0
    names = [e[0] for e in _session_entries(doctor, only)]
    alias = session_aliases(names, real_names)
    lines = [line for name in names for line in _session_errors(name, alias[name], cutoff)]
    lines += _log_errors(ERROR_LINES)
    return [redact(line, mask_urls=True)[:ERROR_TEXT] for line in _clip(lines, ERROR_LINES)] or ['none']


def build(doctor, since=None, real_names=False, only=None):
    """The report as ordered {id, title, lines} sections; ONLY limits sessions and errors to one session.

    DOCTOR is {'reachable': bool, 'data': doctor JSON}; see cli.report_doctor.
    """
    builders = {'version': version_section, 'doctor': doctor_section, 'environment': environment_section,
                'sessions': lambda d: sessions_section(d, real_names, only),
                'errors': lambda d: errors_section(d, since, real_names, only)}
    return [{'id': name, 'title': TITLES[name], 'lines': builders[name](doctor)} for name in SECTIONS]


def render(sections, selected=None, fence=False):
    """Plain text for the chosen section ids (all by default), redacted, at most MAX_LINES lines."""
    chosen = [s for s in sections if selected is None or s['id'] in selected]
    lines = [line for s in chosen for line in (f"## {s['title']}", *s['lines'])]
    text = redact('\n'.join(_clip(lines, MAX_LINES)))
    return f'```\n{text}\n```' if fence else text


def _fits(title, body):
    return len(issue_link(title, body)) <= URL_CAP


def issue_link(title, body):
    return f'https://github.com/{REPO}/issues/new?' + urlencode(
        {'template': TEMPLATE, 'title': title, 'body': body}, safe='')


def summary_lines(sections):
    """Version, install type, platform, doctor failures and the newest errors: what fits a URL."""
    by_id = {s['id']: s['lines'] for s in sections}
    failures = [line for line in by_id.get('doctor', []) if any(mark in line for mark in FAILURE_MARKS)]
    return ['## summary', *by_id.get('version', []), *by_id.get('doctor', [])[:1], *failures,
            '## newest errors', *by_id.get('errors', [])[-5:]]


def issue(sections, title, selected=None):
    """(url, body, full): the prefilled issue URL, the body it carries, and the full report when
    the URL had to carry a summary instead (None otherwise).

    The caller puts `full` on the clipboard for the user to paste below the summary.
    """
    full = render(sections, selected)
    if _fits(title, full):
        return issue_link(title, full), full, None
    chosen = [s for s in sections if selected is None or s['id'] in selected]
    lines = summary_lines(chosen) + ['', 'Full report is on the clipboard: paste it below this line.']
    while len(lines) > 1 and not _fits(title, redact('\n'.join(lines))):
        lines.pop(-2)
    body = redact('\n'.join(lines))
    return issue_link(title, body), body, full
