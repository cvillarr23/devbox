"""On-demand browser processes and acknowledged local-viewer link requests."""
import asyncio
import os
import resource
import shutil
import socket
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit


def validate_url(url):
    if not isinstance(url, str) or len(url) > 8192 or any(ord(c) < 32 for c in url):
        raise ValueError('invalid URL')
    parsed = urlsplit(url)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError('Only HTTP(S) URLs without embedded credentials are supported')
    return url


# Hosts only devbox's own Chrome can reach: the container's loopback and cluster-internal names.
_CONTAINER_HOSTS = ('localhost', '127.0.0.1', '::1', '0.0.0.0')
_CONTAINER_SUFFIXES = ('.localhost', '.svc', '.cluster.local', '.internal')


def panel_available():
    """Whether devbox's own Chrome (Xvfb + noVNC) can run here; never on a native Mac install."""
    return os.environ.get('DEVBOX_BROWSER_PANEL', '1') != '0' and bool(shutil.which('Xvfb'))


def opens_on_host():
    """A native macOS gateway runs on the viewer's machine, so links open in its browser directly."""
    return sys.platform == 'darwin' and os.environ.get('DEVBOX_NATIVE') == '1'


def resolve_target(url, target):
    """`auto` sends container-only URLs to devbox's Chrome and everything else to the viewer.

    Without the panel every link goes to the viewer: the gateway's loopback is then the viewer's.
    """
    if not panel_available():
        return 'local'
    if target != 'auto':
        return target
    host = (urlsplit(url).hostname or '').lower()
    if host in _CONTAINER_HOSTS or host.startswith('127.') or host.endswith(_CONTAINER_SUFFIXES):
        return 'remote'
    return 'local'


def clear_foreign_lock(profile, host=None):
    """Drop Chrome's profile lock when it names another host.

    Chrome writes SingletonLock as a symlink to `<hostname>-<pid>`. After a pod is
    replaced the profile volume keeps the old pod's lock, and Chrome then reports
    the profile as in use on another computer. A lock for this host is left to
    Chrome, which checks the PID itself.
    """
    lock = Path(profile) / 'SingletonLock'
    try:
        owner = os.readlink(lock)
    except OSError:
        return False
    if owner.rpartition('-')[0] == (host or socket.gethostname()):
        return False
    for name in ('SingletonLock', 'SingletonCookie', 'SingletonSocket'):
        try:
            (Path(profile) / name).unlink()
        except FileNotFoundError:
            pass
    return True


# libvncserver, inside x11vnc, checks every descriptor up to the soft open-file limit on each new
# connection, before its greeting. Under a container's unlimited limit that never finishes.
X11VNC_OPEN_FILES = 65536


def _cap_open_files():
    """Lower, never raise, this process's soft open-file limit. Runs in the child before exec."""
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    # RLIM_INFINITY is -1 on Linux, so it does not compare as higher than the cap.
    if soft == resource.RLIM_INFINITY or soft > X11VNC_OPEN_FILES:
        resource.setrlimit(resource.RLIMIT_NOFILE, (X11VNC_OPEN_FILES, hard))


def _preexec(command):
    """Only x11vnc is capped: Chrome and the other panel programs keep the gateway's limit."""
    return _cap_open_files if command[0] == 'x11vnc' else None


class Browser:
    def __init__(self):
        self.processes = []
        self.lock = asyncio.Lock()
        self.requests = {}
        self.viewers = {}
        self.last_open = {}
        self.on_link = None  # called with (session, id, created_at) when a local link is queued
        self.env = {**os.environ, 'DISPLAY': ':99'}

    @staticmethod
    def profile():
        return Path.home() / '.config/devbox-chrome'

    def chrome_command(self):
        command = [os.environ.get('DEVBOX_CHROME', 'google-chrome'), '--no-first-run',
                   '--no-default-browser-check', '--password-store=basic',
                   '--user-data-dir=' + str(self.profile())]
        # Default Docker seccomp prevents Chrome from creating its own namespaces.
        # The browser shares the trusted single-user container; deployments with
        # compatible namespace policy can opt into Chrome's internal sandbox.
        if os.environ.get('DEVBOX_CHROME_SANDBOX', '0') != '1':
            command.append('--no-sandbox')
        return command

    # Fixed desktop; the noVNC client scales it to the panel (resize=scale).
    # Xvfb's RandR exposes a single mode, so x11vnc -xrandr cannot resize it.
    SCREEN = '1440x900x24'

    def xvfb_command(self):
        return ['Xvfb', ':99', '-screen', '0', self.SCREEN, '-nolisten', 'tcp']

    def x11vnc_command(self):
        return ['x11vnc', '-display', ':99', '-localhost', '-rfbport', '5900', '-forever', '-shared', '-nopw']

    async def start(self):
        if not panel_available():
            raise RuntimeError('The Browser panel is off here: links open in your own browser')
        async with self.lock:
            if self.processes and all(p.returncode is None for p in self.processes):
                return
            await self._stop()
            clear_foreign_lock(self.profile())
            commands = [
                self.xvfb_command(),
                ['openbox'],
                self.x11vnc_command(),
                ['websockify', '--web', '/usr/share/novnc', '127.0.0.1:6080', '127.0.0.1:5900'],
                [*self.chrome_command(), 'about:blank'],
            ]
            try:
                for cmd in commands:
                    proc = await asyncio.create_subprocess_exec(*cmd, env=self.env,
                                                               stdout=asyncio.subprocess.DEVNULL,
                                                               preexec_fn=_preexec(cmd))
                    self.processes.append(proc)
                    await asyncio.sleep(.4)
                    if proc.returncode is not None:
                        raise RuntimeError(f'{cmd[0]} failed to start')
            except BaseException:
                await self._stop()
                raise

    async def _stop(self):
        for proc in reversed(self.processes):
            if proc.returncode is None:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), 4)
                except asyncio.TimeoutError:
                    proc.kill()
                    await proc.wait()
        self.processes.clear()

    async def stop(self):
        async with self.lock:
            await self._stop()

    def status(self):
        return {'running': bool(self.processes) and all(p.returncode is None for p in self.processes),
                'available': panel_available()}

    async def open(self, session, url, target):
        validate_url(url)
        if target not in ('local', 'remote', 'auto'):
            raise ValueError('target must be local, remote or auto')
        target = resolve_target(url, target)
        if target == 'remote':
            await self.start()
            proc = await asyncio.create_subprocess_exec(*self.chrome_command(), '--new-tab', url,
                env=self.env, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            await asyncio.wait_for(proc.wait(), 10)
            if proc.returncode:
                raise RuntimeError('Chrome could not open the URL')
            self.last_open[session] = time.time()
            return {'status': 'opened', 'target': target}
        if opens_on_host():
            return await self._open_on_host(url)
        now = time.time()
        self.requests = {k: v for k, v in self.requests.items() if now - v['created_at'] < 3600}
        if len(self.requests) >= 500:
            raise ValueError('Too many pending links; dismiss links before adding more')
        ident = uuid.uuid4().hex
        request = {'id': ident, 'session': session, 'url': url, 'created_at': now,
                   'status': 'pending', 'owner': None, 'lease_until': 0}
        self.requests[ident] = request
        if self.on_link:
            self.on_link(session, ident, now)
        return {'id': ident, 'status': 'pending', 'target': target,
                'message': 'Queued for the session viewer; opening requires browser acknowledgment'}

    @staticmethod
    async def _open_on_host(url):
        proc = await asyncio.create_subprocess_exec('open', url, stdout=asyncio.subprocess.DEVNULL,
                                                    stderr=asyncio.subprocess.DEVNULL)
        if await asyncio.wait_for(proc.wait(), 10):
            raise RuntimeError('macOS could not open the URL')
        return {'status': 'opened', 'target': 'local'}

    def pending(self, session, viewer, active):
        now = time.time()
        if active:
            self.viewers[session] = (viewer, now)
        items = []
        for item in self.requests.values():
            if item['session'] != session or item['status'] in ('opened', 'dismissed'):
                continue
            items.append({**item, 'can_claim': active and (item['owner'] in (None, viewer) or item['lease_until'] < now)})
        return {'links': items, 'browser': self.status(), 'last_remote_open': self.last_open.get(session, 0)}

    def claim(self, session, ident, viewer):
        item = self.requests.get(ident)
        if not item or item['session'] != session:
            raise ValueError('Unknown link request')
        if item['status'] in ('opened', 'dismissed') or (item['status'] == 'claimed' and item['lease_until'] > time.time()) or (item['owner'] not in (None, viewer) and item['lease_until'] > time.time()):
            return {'claimed': False}
        item.update(owner=viewer, lease_until=time.time() + 30, status='claimed')
        return {'claimed': True, 'url': item['url']}

    def ack(self, session, ident, viewer, state):
        item = self.requests.get(ident)
        if not item or item['session'] != session or item['owner'] != viewer:
            raise ValueError('Link is not claimed by this viewer')
        if state not in ('opened', 'blocked', 'dismissed'):
            raise ValueError('Invalid link acknowledgment')
        item.update(status=state)
        return {'status': state}
