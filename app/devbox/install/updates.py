"""The update checker: is a newer devbox release out, and what can this install do about it.

Once per updates.check_every the gateway asks GitHub for the latest release, with the previous
answer's ETag so an unchanged answer is free. Nothing about the install is sent. The answer is
kept in <state>/updates.json and served by GET /api/updates, the dashboard banner and doctor.

A native macOS install can also apply it: the installed release's install-macos.sh runs detached,
verifies the new release, swaps it in and restarts the gateway, or rolls back when it does not
come up. Its outcome lands in <state>/update-status.json, which the restarted gateway reports.
"""
import asyncio
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import aiohttp

from devbox.store import devbox_store as store
from devbox.messaging import message_router
from devbox.install import release
from devbox.paths import APP_ROOT
from devbox.store import settings_registry

API = 'https://api.github.com/repos/cvillarr23/devbox'
SENDER = {'session': 'devbox', 'pane': None}
CYCLE_TICKS = 60  # Runtime.poll ticks between due checks; the interval itself is updates.check_every
REFRESH_GAP = 60  # seconds a forced check (?refresh=1, devbox update --check) waits after the last one
NOTES_LIMIT = 20000
VERSION = re.compile(r'v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?')
WORK_FILES = 'https://raw.githubusercontent.com/cvillarr23/devbox/v%s'
INSTALLER = APP_ROOT.parent / 'scripts/install-macos.sh'
STALE_RUN = 1800  # seconds after which a run that never reported is taken to have died
FINAL = ('ok', 'rolled_back', 'failed')


def parse_version(text):
    """A sort key for "X.Y.Z" or "X.Y.Z-pre", with a pre-release before its release; None if it isn't one."""
    match = VERSION.fullmatch(text or '')
    if not match:
        return None
    pre = match[4]
    tail = (1,) if pre is None else (0, *((0, int(p), '') if p.isdigit() else (1, 0, p) for p in pre.split('.')))
    return (int(match[1]), int(match[2]), int(match[3]), tail)


def newer(candidate, current):
    a, b = parse_version(candidate), parse_version(current)
    return bool(a and b and a > b)


def install_kind(env=None):
    """native (the macOS installer), kubernetes or docker: what an update has to go through."""
    env = os.environ if env is None else env
    if env.get('DEVBOX_NATIVE'):
        return 'native'
    return 'kubernetes' if env.get('KUBERNETES_SERVICE_HOST') else 'docker'


def release_info(raw):
    """The fields devbox shows of one GitHub release."""
    assets = {asset.get('name') for asset in raw.get('assets') or ()}
    return {'version': (raw.get('tag_name') or '').lstrip('v'), 'notes': (raw.get('body') or '')[:NOTES_LIMIT],
            'url': raw.get('html_url') or '', 'prerelease': bool(raw.get('prerelease')),
            'published_at': raw.get('published_at'),
            'verified': {'SHA256SUMS', 'SHA256SUMS.minisig'} <= assets}


def pick_release(releases, channel):
    """The newest release CHANNEL offers: never a draft, a pre-release only on the pre-release channel."""
    offered = [r for r in releases if not r.get('draft') and parse_version(r.get('tag_name'))
               and (channel == 'pre-release' or not r.get('prerelease'))]
    return max(offered, key=lambda r: parse_version(r['tag_name']), default=None)


def releases_url(channel):
    """What CHANNEL reads. The pre-release list is as long as GitHub allows, because the desktop app's
    desktop-v* releases are in it too and must not push the gateway's out."""
    return API + ('/releases?per_page=100' if channel == 'pre-release' else '/releases/latest')


def state_path():
    return Path(store.state_dir()) / 'updates.json'


def load_state():
    try:
        state = json.loads(state_path().read_text())
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def save_state(state):
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(state, indent=2))
    tmp.replace(path)


async def fetch(url, headers):
    """(status, etag, JSON body or None) of one GET. trust_env: HTTPS_PROXY and the CA bundle apply."""
    timeout = aiohttp.ClientTimeout(total=20)
    async with aiohttp.ClientSession(timeout=timeout, trust_env=True) as session:
        async with session.get(url, headers=headers) as response:
            body = await response.json(content_type=None) if response.status == 200 else None
            return response.status, response.headers.get('ETag'), body


async def check(state, channel, now=None, get=None):
    """STATE after asking GitHub once (through GET, default fetch); a 304 keeps the release the last answer named."""
    now = time.time() if now is None else now
    get = get or fetch
    url = releases_url(channel)
    headers = {'Accept': 'application/vnd.github+json', 'User-Agent': 'devbox/%s' % release.version()}
    if state.get('url') == url and state.get('etag'):
        headers['If-None-Match'] = state['etag']
    try:
        status, etag, body = await get(url, headers)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
        return {**state, 'checked_at': now, 'error': 'cannot reach GitHub (%s)' % type(exc).__name__}
    if status == 304:
        return {**state, 'checked_at': now, 'error': None}
    if status not in (200, 404):  # 404: the repository has no release yet
        return {**state, 'checked_at': now, 'error': 'GitHub answered %d' % status}
    picked = pick_release(body if isinstance(body, list) else [body] if body else [], channel)
    return {'url': url, 'etag': etag, 'checked_at': now, 'error': None,
            'latest': release_info(picked) if picked else None, 'last_result': state.get('last_result')}


def due(state, channel, now):
    """True when check_every has passed since the last check, or the channel changed since."""
    every = settings_registry.parse_duration(settings_registry.get('updates.check_every'))
    return state.get('url') != releases_url(channel) or now - (state.get('checked_at') or 0) >= every


async def refresh(force=False):
    """Check now when due (or FORCEd, at most once a REFRESH_GAP) and keep the answer; the new state."""
    state, now = load_state(), time.time()
    channel = settings_registry.get('updates.channel')
    if force and now - (state.get('checked_at') or 0) < REFRESH_GAP and state.get('url') == releases_url(channel):
        return state
    if not force and not due(state, channel, now):
        return state
    new = await check(state, channel, now)
    if new.get('error') and new['error'] != state.get('error'):
        print('updates: %s' % new['error'], file=sys.stderr, flush=True)
    await asyncio.to_thread(save_state, new)
    return new


async def cycle(rt):
    """Runtime.poll's update job: report a finished update, check when due unless updates.mode
    is off, and in auto mode install a verified release at a safe moment."""
    await pick_up_result(rt)
    mode = settings_registry.get('updates.mode')
    if mode == 'off':
        return
    state = await refresh()
    offer = available(state, settings_registry.get('updates.channel'))
    if mode == 'auto' and _auto_installable(offer, state) and safe_moment(rt)[0]:
        print('updates: installing v%s on its own (updates.mode = auto)' % offer['version'], flush=True)
        apply(offer['version'])


def _auto_installable(offer, state):
    """A verified release for a native install that has not already failed to install."""
    if not offer or not offer.get('verified') or install_kind() != 'native':
        return False
    last = state.get('last_result') or {}
    return not (last.get('to') == 'v' + offer['version'] and last.get('state') in ('failed', 'rolled_back'))


def in_window(window, minutes):
    """True when MINUTES after midnight falls in WINDOW ((start, end), or None for any time); it may cross midnight."""
    if window is None:
        return True
    start, end = window
    return start <= minutes < end if start < end else minutes >= start or minutes < end


def safe_moment(rt, now=None):
    """(True, '') when an update would interrupt nothing, else (False, why not).

    No agent works or waits on a prompt, nobody is typing into a session, no session is
    starting, no dotfiles sync runs, and the time is inside updates.window when one is set.
    """
    for name, node in list(rt.hub.nodes.items()):
        if node.get('state') in ('working', 'waiting') or node.get('prompts'):
            return False, '%s is %s' % (name, 'waiting on a prompt' if node.get('prompts') else node['state'])
        if node.get('typing'):
            return False, 'someone is typing into %s' % name
    if getattr(rt, 'dotfiles', None) and rt.dotfiles.running:
        return False, 'a dotfiles %s is running' % rt.dotfiles.running['kind']
    if rt.spawning or any(entry.get('connection') == 'starting' for entry in list(rt.sessions.values())):
        return False, 'a session is starting'
    local = time.localtime(time.time() if now is None else now)
    window = settings_registry.parse_window(settings_registry.get('updates.window'))
    if not in_window(window, local.tm_hour * 60 + local.tm_min):
        return False, 'outside the update window %s' % settings_registry.get('updates.window')
    return True, ''


def status_path():
    return Path(store.state_dir()) / 'update-status.json'


def read_status():
    try:
        status = json.loads(status_path().read_text())
    except (OSError, ValueError):
        return None
    return status if isinstance(status, dict) else None


def running(now=None):
    """True while an installer run started here has not reported an outcome."""
    status = read_status()
    now = time.time() if now is None else now
    return bool(status and status.get('state') not in FINAL and now - (status.get('at') or 0) < STALE_RUN)


def apply(version, verified=True):
    """Start the installer for VERSION, detached so it outlives the gateway it restarts.

    It runs with --unattended (never sudo, never a prompt) and, unless the user accepted an
    unverified release, --require-verified. Its own session keeps it out of the LaunchAgent's
    process group, which launchd ends with the old gateway.
    """
    if install_kind() != 'native':
        raise ValueError('Only a native macOS install updates itself')
    if running():
        raise ValueError('An update is already running')
    path = status_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'from': 'v' + release.version(), 'to': 'v' + version, 'state': 'starting',
                                'error': '', 'at': int(time.time())}))
    command = ['/bin/bash', str(INSTALLER), '--version', version, '--unattended', '--status-file', str(path)]
    subprocess.Popen(command + (['--require-verified'] if verified else []), stdin=subprocess.DEVNULL,
                     start_new_session=True, cwd=str(Path.home()))
    print('updates: started the installer for v%s' % version, flush=True)


async def pick_up_result(rt, now=None):
    """Once per outcome: log it, keep it for the banner and, with updates.notify_pms, tell the PMs."""
    status, state = read_status(), load_state()
    if not status or status == state.get('last_result'):
        return
    now = time.time() if now is None else now
    if status.get('state') not in FINAL:
        if now - (status.get('at') or 0) < STALE_RUN:
            return
        status = {**status, 'state': 'failed', 'error': 'the installer stopped without an outcome; see the gateway log'}
    print('updates: %s' % describe_result(status), flush=True)
    await asyncio.to_thread(save_state, {**state, 'last_result': status})
    if settings_registry.get('updates.notify_pms'):
        await notify_pms(rt, describe_result(status))


def describe_result(status):
    if status['state'] == 'ok':
        return 'devbox updated from %s to %s' % (status.get('from') or 'a fresh install', status.get('to'))
    if status['state'] == 'rolled_back':
        return 'devbox %s did not start and was rolled back to %s: %s' % (
            status.get('to'), status.get('from'), status.get('error'))
    return 'devbox update to %s failed: %s' % (status.get('to'), status.get('error'))


def top_level_pms(rt):
    """Sessions with children and no parent: the PMs an update notice goes to."""
    return [name for name, node in list(rt.hub.nodes.items())
            if not node.get('parent') and node.get('children') and node.get('kind') != 'shell']


async def notify_pms(rt, body):
    for name in top_level_pms(rt):
        try:
            pane = message_router._primary_pane(rt, name)
            await message_router._route(rt, SENDER, name, pane, 'update', body)
        except (OSError, ValueError) as exc:
            print('updates: could not tell %s: %s' % (name, exc), file=sys.stderr, flush=True)


def available(state, channel, current=None):
    """The release to offer, or None: newer than this one and still on the chosen channel."""
    latest = state.get('latest')
    current = release.version() if current is None else current
    if not latest or (latest.get('prerelease') and channel != 'pre-release'):
        return None
    return latest if newer(latest.get('version'), current) else None


def instructions(kind, version):
    """What the user does to update this kind of install to VERSION."""
    if kind == 'native':
        return {'text': 'Update now runs the installer for v%s and restarts devbox; sessions keep running.' % version,
                'commands': ['scripts/install-macos.sh --version %s' % version]}
    if kind == 'kubernetes':
        return {'text': 'Managed by Argo CD: its Image Updater rolls out v%s. Nothing to run here.' % version,
                'commands': []}
    base = WORK_FILES % version
    return {'text': 'The container cannot replace its own image. From the folder with compose.yaml:',
            'commands': ['docker compose pull && docker compose up -d'],
            'work_profile': ['curl -fsSLo compose.yaml %s/compose.work.yaml' % base,
                             'curl -fsSLo config/seccomp-docker.json %s/config/seccomp-docker.json' % base,
                             'curl -fsSLo .env.work.example %s/.env.work.example  # compare with your .env' % base,
                             'docker compose pull && docker compose up -d'],
            'checkout': ['git fetch --tags && git checkout v%s' % version,
                         'docker compose pull && docker compose up -d']}


def helpers(rt):
    """{environment: release} each connected remote helper reported in its hello."""
    found = {}
    for name, remote in list(rt.remotes.items()):
        environment = (rt.sessions.get(name) or {}).get('environment')
        if environment and getattr(remote, 'version', None):
            found[environment] = remote.version
    return found


def summary(rt, state=None, env=None):
    """GET /api/updates: this release, the newest one offered and how to get it."""
    state = load_state() if state is None else state
    channel = settings_registry.get('updates.channel')
    kind = install_kind(env)
    offer = available(state, channel)
    return {'current': release.version(), 'latest': state.get('latest'), 'available': offer is not None,
            'kind': kind, 'mode': settings_registry.get('updates.mode'), 'channel': channel,
            'checked_at': state.get('checked_at'), 'error': state.get('error'),
            'instructions': instructions(kind, offer['version']) if offer else None,
            'helpers': helpers(rt), 'last_result': state.get('last_result'),
            'running': running(), 'safe': dict(zip(('ok', 'reason'), safe_moment(rt)))}


def doctor(rt):
    """The doctor line: versions and whether an update waits, without the notes."""
    info = summary(rt)
    return {'current': info['current'], 'latest': (info['latest'] or {}).get('version'),
            'available': info['available'], 'kind': info['kind'], 'mode': info['mode'],
            'checked_at': info['checked_at'], 'error': info['error'], 'helpers': info['helpers']}
