"""The release gate on devbox-dev: do the sessions survive a release's restart, conversations intact?

Argo CD runs it in hook Jobs beside devbox-dev (homelab-deployment apps/devbox-dev-release) each
time devbox-dev syncs to a new release tag, with kubectl rights in that namespace:

  python3 -m release_gate snapshot   PreSync: make sure the canary sessions exist, then record
                                     every connected session and each Claude session's conversation
  python3 -m release_gate check      PostSync: wait for each recorded session to be connected again
                                     and each Claude session to run `claude --resume` of the same
                                     conversation, then report

The report is a "devbox-dev gate" commit status on the release commit and, on a pass, a
homelab-deployment PR rolling devbox-trial to the release, opened (never merged) once the release
is published. Both go through the devbox-release GitHub App (RELEASE_APP_ID, RELEASE_APP_KEY).

It reads the pods with `kubectl exec`, not with code inside them, so the release being replaced
does not need to know about the gate.
"""
import argparse
import base64
import calendar
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

import jwt

NAMESPACE = os.environ.get('RELEASE_GATE_NAMESPACE', 'devbox-dev')
GATEWAY = ('deploy/devbox', 'devbox')
WORKERS = ('deploy/devbox-workers', 'workers')
SNAPSHOT = 'release-gate-snapshot'
CANARIES = {'gate-claude': {'agent': 'claude', 'model': 'haiku', 'prompt': 'Reply with OK and nothing else.'},
            'gate-shell': None,
            'gate-pi': {'agent': 'pi', 'prompt': 'Reply with OK and nothing else.'}}
API = 'https://api.github.com'
DEVBOX = 'cvillarr23/devbox'
HOMELAB = 'cvillarr23/homelab-deployment'
STATUS_CONTEXT = 'devbox-dev gate'
TRIAL_APP = 'argo-controllers/devbox-trial.yaml'
TRIAL_BACKUP = 'apps/devbox-trial-backup/cronjobs.yaml'
VERSION_RE = re.compile(r'^v?\d+\.\d+\.\d+$')

# Runs in the workers pod: each session's remembered Claude or Pi conversation, the conversation
# each running agent process resumed, by the zellij session it runs in, and whether Pi exists.
PROBE = r'''
import json, os, shutil
from pathlib import Path
root = os.path.join(os.environ.get("DEVBOX_STATE_DIR", "/data"), "sessions")
remembered, running = {}, {}
for name in os.listdir(root):
    try:
        r = json.load(open(os.path.join(root, name, "resume.json")))
    except (OSError, ValueError):
        continue
    if r.get("agent") in ("claude", "pi") and r.get("session_id"):
        remembered[name] = r["session_id"]
def agent_of(argv):
    base = os.path.basename(argv[0]) if argv else ""
    if base in ("claude", "pi"):
        return base
    if base in ("node", "nodejs") and len(argv) > 1:
        script = argv[1]
        if "/@anthropic-ai/claude-code/" in script:
            return "claude"
        if ("/@earendil-works/pi-coding-agent/" in script or script.endswith("/node_modules/.bin/pi")
                or "/pi/agent/install/" in script):
            return "pi"
    return ""
def resumed_of(argv, agent):
    if agent == "claude":
        return argv[argv.index("--resume") + 1] if "--resume" in argv[:-1] else ""
    for flag in ("--session", "--session-id"):
        if flag in argv:
            following = argv[argv.index(flag) + 1:]
            if following and not following[0].startswith("-"):
                return following[0]
        for arg in argv[1:]:
            if arg.startswith(flag + "="):
                return arg.split("=", 1)[1]
    return ""
for pid in filter(str.isdigit, os.listdir("/proc")):
    try:
        argv = open("/proc/%s/cmdline" % pid, "rb").read().decode().split("\0")
        env = dict(e.split("=", 1) for e in open("/proc/%s/environ" % pid, "rb").read().decode().split("\0") if "=" in e)
    except (OSError, UnicodeDecodeError):
        continue
    agent = agent_of(argv)
    if not agent or "ZELLIJ_SESSION_NAME" not in env:
        continue
    running.setdefault(env["ZELLIJ_SESSION_NAME"], []).append(resumed_of(argv, agent))
pi = shutil.which("pi")
if not pi:
    local = Path(os.path.expanduser("~/.pi/agent/bin/pi"))
    pi = str(local) if local.is_file() and os.access(local, os.X_OK) else ""
print(json.dumps({"remembered": remembered, "running": running, "pi": bool(pi)}))
'''


def kubectl(*args, stdin=None):
    """Run kubectl in NAMESPACE; its stdout, or CalledProcessError."""
    return subprocess.run(['kubectl', '-n', NAMESPACE, *args], input=stdin, capture_output=True,
                          text=True, check=True, timeout=60).stdout


def in_pod(pod, *command, stdin=None):
    target, container = pod
    return kubectl('exec', '-i' if stdin else '-q', target, '-c', container, '--', *command, stdin=stdin)


def gateway(method, path, body=None):
    """A gateway API call from inside its pod (devbox-dev's proxy auth lets localhost through)."""
    args = ['curl', '-fsS', '-X', method, 'http://localhost:7680' + path]
    if body is not None:
        args += ['-H', 'Content-Type: application/json', '--data-binary', '@-']
    return json.loads(in_pod(GATEWAY, *args, stdin=None if body is None else json.dumps(body)) or 'null')


def live_sessions():
    """{name: (connection, agent)} from the gateway."""
    return {s['name']: (s.get('connection', ''), (s.get('resume') or {}).get('agent', ''))
            for s in gateway('GET', '/api/sessions')}


def probe():
    return json.loads(in_pod(WORKERS, 'python3', '-c', PROBE))


# ---- snapshot ----

def canaries_for(found):
    """The canaries to run: Claude, a shell, and Pi when the workers pod has Pi installed."""
    return {name: spawn for name, spawn in CANARIES.items() if name != 'gate-pi' or found.get('pi')}


def ensure_canaries(live, canaries=None):
    """Start the canary sessions that are missing: one Claude conversation, one plain shell and,
    when Pi is installed, one Pi conversation, so the gate never passes on a devbox-dev that
    happens to have no sessions."""
    for name, spawn in (CANARIES if canaries is None else canaries).items():
        if name in live:
            continue
        if spawn:
            gateway('POST', '/api/spawn', {'name': name, **spawn})
        else:
            gateway('POST', '/api/sessions', {'name': name})
        print('release-gate: started canary session %s' % name, flush=True)


def recorded(live, found):
    """The snapshot's sessions: each connected one, with the conversation a Claude session runs."""
    sessions = []
    for name, (connection, _agent) in sorted(live.items()):
        if connection != 'connected':
            continue
        conversation = found['remembered'].get(name, '') if found['running'].get(name) else ''
        sessions.append({'name': name, 'conversation': conversation})
    return sessions


def take_snapshot(wait=120):
    """Record the sessions once each canary is connected and its agent has a conversation."""
    canaries = canaries_for(probe())
    ensure_canaries(live_sessions(), canaries)
    deadline = time.time() + wait
    while True:
        live, found = live_sessions(), probe()
        sessions = recorded(live, found)
        ready = {s['name']: s for s in sessions}
        if (all(n in ready for n in canaries) and ready['gate-claude']['conversation']
                and ('gate-pi' not in canaries or ready['gate-pi']['conversation'])):
            return {'taken_at': int(time.time()), 'version': about_version(), 'sessions': sessions}
        if time.time() > deadline:
            raise SystemExit('release-gate: the canary sessions did not come up: %s' % sorted(ready))
        time.sleep(5)


def about_version():
    return gateway('GET', '/api/settings/about').get('version', '')


def save(snapshot):
    manifest = kubectl('create', 'configmap', SNAPSHOT, '--from-literal=snapshot.json=' + json.dumps(snapshot),
                       '--dry-run=client', '-o', 'yaml')
    kubectl('apply', '-f', '-', stdin=manifest)


def load():
    return json.loads(kubectl('get', 'configmap', SNAPSHOT, '-o', 'jsonpath={.data.snapshot\\.json}'))


# ---- check ----

def failures(snapshot, live, found):
    """One line per recorded session that did not come back as it was; empty on a pass."""
    out = []
    for s in snapshot['sessions']:
        connection = live.get(s['name'], ('missing', ''))[0]
        if connection != 'connected':
            out.append('%s is %s' % (s['name'], connection))
        elif s['conversation'] and s['conversation'] not in found['running'].get(s['name'], []):
            out.append('%s did not resume conversation %s' % (s['name'], s['conversation']))
    return out


def stale_pods(taken_at):
    """The gateway and workers pods that started before the snapshot: they have not restarted yet."""
    pods = json.loads(kubectl('get', 'pods', '-l', 'app in (devbox,devbox-workers)', '-o', 'json'))['items']
    started = {p['metadata']['name']: p['status'].get('startTime', '') for p in pods}
    return sorted(name for name, at in started.items()
                  if not at or calendar.timegm(time.strptime(at, '%Y-%m-%dT%H:%M:%SZ')) < taken_at)


def run_check(snapshot, timeout):
    """Failures once every recorded session is back, or the last ones seen when TIMEOUT runs out."""
    deadline, problems = time.time() + timeout, ['nothing checked yet']
    while time.time() < deadline:
        try:
            stale = stale_pods(snapshot['taken_at'])
            problems = (['%s has not restarted since the snapshot' % ', '.join(stale)] if stale
                        else failures(snapshot, live_sessions(), probe()))
        except (subprocess.SubprocessError, ValueError) as exc:
            problems = ['devbox-dev is not answering: %s' % str(exc).strip()[:200]]
        if not problems:
            return []
        time.sleep(10)
    return problems


# ---- report ----

def github(method, path, token, body=None, ok_missing=False):
    req = urllib.request.Request(API + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json',
                                          'X-GitHub-Api-Version': '2022-11-28'})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b'null')
    except urllib.error.HTTPError as exc:
        if ok_missing and exc.code == 404:
            return None
        raise RuntimeError('%s %s: HTTP %s %s' % (method, path, exc.code, exc.read()[:300])) from exc


def app_token():
    """An installation token of the devbox-release App, for the account that owns both repos."""
    now = int(time.time())
    assertion = jwt.encode({'iat': now - 60, 'exp': now + 540, 'iss': os.environ['RELEASE_APP_ID']},
                           os.environ['RELEASE_APP_KEY'], algorithm='RS256')
    install = github('GET', '/repos/%s/installation' % DEVBOX, assertion)
    return github('POST', '/app/installations/%s/access_tokens' % install['id'], assertion)['token']


def post_status(token, sha, problems):
    description = 'sessions came back and resumed' if not problems else '; '.join(problems)
    github('POST', '/repos/%s/statuses/%s' % (DEVBOX, sha), token, {
        'state': 'failure' if problems else 'success', 'context': STATUS_CONTEXT,
        'description': description[:140]})


def skipped_releases(token, before, tag):
    """Published releases newer than BEFORE (the version devbox-dev ran) and older than TAG: ones
    devbox-dev never ran, because a devbox-dev-deploy.sh hold or a failed sync held it back."""
    if not VERSION_RE.match(before or ''):
        return []
    releases = github('GET', '/repos/%s/releases?per_page=50' % DEVBOX, token)
    tags = [r['tag_name'] for r in releases if not r.get('draft') and VERSION_RE.match(r['tag_name'])]
    return sorted((t for t in tags if version_key(before) < version_key(t) < version_key(tag)), key=version_key)


def mark_skipped(token, skipped, tag):
    """An error status on each skipped release, so it doesn't read as gated."""
    for old in skipped:
        sha = github('GET', '/repos/%s/commits/%s' % (DEVBOX, old), token)['sha']
        github('POST', '/repos/%s/statuses/%s' % (DEVBOX, sha), token, {
            'state': 'error', 'context': STATUS_CONTEXT,
            'description': 'not gated: devbox-dev was held or skipped it, and went on to %s' % tag})


def published_release(token, tag, wait):
    """The published release for TAG, waiting up to WAIT seconds for its draft to be published."""
    deadline = time.time() + wait
    while True:
        release = github('GET', '/repos/%s/releases/tags/%s' % (DEVBOX, tag), token, ok_missing=True)
        if release or time.time() > deadline:
            return release
        time.sleep(30)


def trial_pin(app_yaml):
    found = re.search(r'^    targetRevision: (v\d+\.\d+\.\d+)$', app_yaml, re.M)
    return found.group(1) if found else ''


def trial_files(files, old, new):
    """FILES ({path: text}) with devbox-trial moved from tag OLD to NEW, as in #193."""
    o, n = old.lstrip('v'), new.lstrip('v')
    app = files[TRIAL_APP].replace('targetRevision: ' + old + '\n', 'targetRevision: ' + new + '\n')
    app = app.replace('(devbox %s,' % old, '(devbox %s,' % new)
    backup = files[TRIAL_BACKUP].replace('ghcr.io/cvillarr23/devbox:%s\n' % o, 'ghcr.io/cvillarr23/devbox:%s\n' % n)
    return {TRIAL_APP: app, TRIAL_BACKUP: backup}


def version_key(tag):
    return tuple(int(p) for p in tag.lstrip('v').split('.'))


def trial_body(tag, release, snapshot):
    names = ', '.join(s['name'] for s in snapshot['sessions'])
    skipped = snapshot.get('skipped') or []
    note = ('\n\ndevbox-dev went straight from %s to %s, so %s never ran there on its own; this gate covers '
            'their changes together.' % (snapshot.get('version'), tag, ', '.join(skipped))) if skipped else ''
    return ('Rolls devbox-trial to devbox %s. The release gate passed on devbox-dev: %d sessions (%s) came back '
            'connected after the restart from %s, and every Claude or Pi session resumed its conversation.%s\n\n'
            '## Release notes\n\n%s\n\nOpened by the devbox-dev release gate (devbox `app/devbox/install/release_gate.py`). '
            'Merging it restarts devbox-trial.' % (tag, len(snapshot['sessions']), names,
                                                   snapshot.get('version') or 'the previous release', note,
                                                   (release.get('body') or '').strip()))


def open_trial_pr(token, tag, release, snapshot):
    """Open the devbox-trial PR for TAG unless trial is already there or the PR exists; close
    older open gate PRs, which this one supersedes. Returns the PR URL, or ''."""
    main = github('GET', '/repos/%s/git/ref/heads/main' % HOMELAB, token)['object']['sha']
    files = {path: base64.b64decode(github('GET', '/repos/%s/contents/%s?ref=%s' % (HOMELAB, path, main), token)
                                    ['content']).decode() for path in (TRIAL_APP, TRIAL_BACKUP)}
    old = trial_pin(files[TRIAL_APP])
    if not old or version_key(old) >= version_key(tag):
        print('release-gate: devbox-trial is at %s; no PR for %s' % (old or '?', tag), flush=True)
        return ''
    branch = 'devbox-trial-' + tag
    open_prs = github('GET', '/repos/%s/pulls?state=open&per_page=100' % HOMELAB, token)
    for pr in open_prs:
        if pr['head']['ref'] == branch:
            return pr['html_url']
    changed = trial_files(files, old, tag)
    tree = github('POST', '/repos/%s/git/trees' % HOMELAB, token, {'base_tree': main, 'tree': [
        {'path': path, 'mode': '100644', 'type': 'blob', 'content': text} for path, text in changed.items()]})
    commit = github('POST', '/repos/%s/git/commits' % HOMELAB, token, {
        'message': 'devbox-trial: devbox %s' % tag, 'tree': tree['sha'], 'parents': [main]})
    github('POST', '/repos/%s/git/refs' % HOMELAB, token, {'ref': 'refs/heads/' + branch, 'sha': commit['sha']})
    pr = github('POST', '/repos/%s/pulls' % HOMELAB, token, {
        'title': 'devbox-trial: devbox %s' % tag, 'head': branch, 'base': 'main',
        'body': trial_body(tag, release, snapshot)})
    for older in open_prs:
        if older['head']['ref'].startswith('devbox-trial-v'):
            supersede(token, older, pr)
    return pr['html_url']


def supersede(token, older, pr):
    github('POST', '/repos/%s/issues/%s/comments' % (HOMELAB, older['number']), token,
           {'body': 'Superseded by #%s, which rolls devbox-trial to a newer release.' % pr['number']})
    github('PATCH', '/repos/%s/pulls/%s' % (HOMELAB, older['number']), token, {'state': 'closed'})


def report(snapshot, tag, problems, release_wait):
    """Post the result on release TAG, and on a pass open the trial PR. Skipped for a deploy that is
    not TAG's commit (a PR or branch deployed to devbox-dev with devbox-dev-deploy.sh), and
    without the App's credentials."""
    if not os.environ.get('RELEASE_APP_ID') or not os.environ.get('RELEASE_APP_KEY'):
        print('release-gate: no devbox-release App credentials; not reporting', flush=True)
        return
    token = app_token()
    sha = (github('GET', '/repos/%s/commits/%s' % (DEVBOX, tag), token, ok_missing=True) or {}).get('sha', '')
    deployed = os.environ.get('RELEASE_GATE_REVISION', '')
    if not sha or (deployed and deployed != sha):
        print('release-gate: devbox-dev runs %s, not release %s; not reporting' % (deployed[:7] or '?', tag), flush=True)
        return
    post_status(token, sha, problems)
    skipped = skipped_releases(token, snapshot.get('version', ''), tag)
    if skipped:
        print('release-gate: devbox-dev never ran %s; marking them not gated' % ', '.join(skipped), flush=True)
        mark_skipped(token, skipped, tag)
    if problems:
        return
    release = published_release(token, tag, release_wait)
    if not release:
        print('release-gate: %s is not published; no trial PR' % tag, flush=True)
        return
    url = open_trial_pr(token, tag, release, {**snapshot, 'skipped': skipped})
    if url:
        print('release-gate: devbox-trial PR %s' % url, flush=True)


# ---- commands ----

def snapshot_command(args):
    snapshot = take_snapshot()
    save(snapshot)
    print('release-gate: recorded %s on %s' % (', '.join(
        s['name'] + ('@' + s['conversation'][:8] if s['conversation'] else '') for s in snapshot['sessions']),
        snapshot['version']), flush=True)


def check_command(args):
    snapshot = load()
    problems = run_check(snapshot, args.timeout)
    tag = 'v' + about_version()
    for line in problems or ['pass: %d sessions came back on %s' % (len(snapshot['sessions']), tag)]:
        print('release-gate: ' + line, flush=True)
    if not args.no_report:
        report(snapshot, tag, problems, args.release_wait)
    return 1 if problems else 0


def parser():
    p = argparse.ArgumentParser(prog='python3 -m release_gate', description=__doc__.split('\n')[0])
    sub = p.add_subparsers(dest='command', required=True)
    sub.add_parser('snapshot', help='record the sessions before devbox-dev restarts')
    check = sub.add_parser('check', help='after the restart: did every recorded session come back?')
    check.add_argument('--timeout', type=int, default=600, help='seconds to wait for the sessions')
    check.add_argument('--release-wait', type=int, default=1800,
                       help='seconds to wait for the release to be published before the trial PR')
    check.add_argument('--no-report', action='store_true', help='print the result only')
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    if args.command == 'snapshot':
        snapshot_command(args)
        return 0
    return check_command(args)


if __name__ == '__main__':
    sys.exit(main())
