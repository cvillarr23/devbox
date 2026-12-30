"""Single-user session lifecycle, remote control, and explicit TCP forwards."""
import asyncio
import contextlib
import datetime
import functools
import itertools
import json
import os
import re
import signal
import socket
import sys
import time
import uuid
from pathlib import Path

from devbox.agents import agent_state
from devbox.agents import pi_install, pi_models
from devbox.store import devbox_store as store
from devbox.store import environments
from devbox.store import events
from devbox.store import providers
from devbox.store import history
from devbox.store import pane_layouts
from devbox.store import stats
from devbox.store import stats_collector
from devbox.runtime import spawn as child_session
from devbox.secrets import auth_relay
from devbox.secrets import key_ref
from devbox.secrets import secrets_config
from devbox.widgets import board
from devbox.agents import listen_ports
from devbox.install import bootstrap
from devbox.ci import ci_waits
from devbox.ci import github_health
from devbox.ci import pr_events
from devbox.install import diagnostics
from devbox.runtime import git_info
from devbox.messaging import hook_context
from devbox.messaging import message_router
from devbox.messaging import messages
from devbox.runtime import account_models
from devbox.runtime import attention
from devbox.runtime import auto_actions
from devbox.runtime import notify
from devbox.runtime import model_choice
from devbox.runtime import provider_models
from devbox.runtime import provider_spend
from devbox.runtime import spend_watch
from devbox.install import release
from devbox.store import settings_registry
from devbox.ci import pr_watcher
from devbox.agents import git_status
from devbox.agents import prompt_answer
from devbox.agents import prompt_templates
from devbox.runtime import status_hub
from devbox.runtime import succession
from devbox.runtime import target_archive
from devbox.runtime import terminal_ports
from devbox.runtime import uploads
from devbox.runtime import watches
from devbox.install import dotfiles
from devbox.install import updates
from devbox.store import user_config
from devbox.widgets import widgets
from devbox.store import work_items
from devbox.runtime.browser import Browser
from devbox.paths import APP_ROOT

ROOT = APP_ROOT


def ttyd_client_options():
    """ttyd client options for every terminal page (ttyd's own and driftty).

    No "leave site?" prompt: the session lives on in Zellij, so closing the tab loses nothing.
    No COLSxROWS overlay: it flashes on every refit, e.g. when a child is switched to."""
    return ['-t', 'disableLeaveAlert=true', '-t', 'disableResizeOverlay=true']



DEFAULT_SPAWN_LIMIT = 5
TERMINAL_START_SECONDS = 5
STATS_FLUSH_TICKS = 300  # poll ticks (seconds) between two writes of the tick meter to the stats folder


def spawn_limit():
    """Live children one parent may have: DEVBOX_SPAWN_LIMIT, else `[spawn] limit` in the user
    config (re-read on change, so no restart), else 5. 0 means no limit; a bad config value is ignored."""
    env = os.environ.get('DEVBOX_SPAWN_LIMIT', '').strip()
    if env:
        return int(env)
    value = user_config.section('spawn').get('limit')
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return DEFAULT_SPAWN_LIMIT



def _lost_port(port):
    """False, to try another port, when the ttyd that ended did so because PORT is taken."""
    if terminal_ports.taken(port):
        return False
    raise RuntimeError('Terminal process failed to start')


def _typing_mirror(name):
    """NAME's user-typing lease as a helper mirrors it ({"holder", "ttl"}), or None to clear it."""
    lease = store.typing_held(name)
    return lease and {'holder': lease['holder'], 'ttl': lease['until'] - time.time()}


def _same_prompt(watched, prompt):
    """Whether PROMPT, pending now, is the one a digest was urgent about (by id when it recorded one)."""
    if watched.get('prompt_id') is not None:
        return prompt.get('id') == watched['prompt_id']
    return prompt.get('type') == watched['type']


def _pm_cache(node):
    """{last_at, ttl} of a PM's prompt cache from its tree node's usage (the transcript's last turn), for the
    digest's wake timing; None when its agent has recorded none."""
    usage = node.get('usage') or {}
    stamp, ttl = usage.get('last_at'), usage.get('ttl')
    if not (isinstance(stamp, str) and isinstance(ttl, (int, float))):
        return None
    try:
        last = datetime.datetime.fromisoformat(stamp.replace('Z', '+00:00'))
    except ValueError:
        return None
    if last.tzinfo is None:
        last = last.replace(tzinfo=datetime.timezone.utc)
    return {'last_at': last.timestamp(), 'ttl': ttl}


class Remote:
    def __init__(self, config):
        self.config = config
        self.proc = None
        self.lock = asyncio.Lock()
        self.features = frozenset()  # what the helper announced in hello (release.FEATURES)
        self.version = None  # the helper's release, shown under Settings > Updates

    async def _open(self):
        self.proc = await asyncio.create_subprocess_exec(
            *environments.transport(self.config, environments.helper_command(self.config, 'rpc')),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, limit=2_000_000)
        return await self.call({'operation': 'hello'})

    async def connect(self):
        """Open the control connection; with auto_bootstrap, reinstall a helper of another release.

        Bootstrap writes agent hook configuration into the target's home, so it runs on its
        own only for environments that set auto_bootstrap: true. Otherwise a version mismatch
        is only logged. A helper differs when its release or its bundle content does: builds of
        one release (devbox-dev on :main) share a version. Running processes are untouched either way.
        """
        hello = await self._open()
        if hello.get('version') != release.version() or hello.get('bundle') != bootstrap.bundle_hash():
            if self.config.get('auto_bootstrap'):
                await self.close()
                await bootstrap.bootstrap(self.config)
                hello = await self._open()
            else:
                print(f"Target helper is release {hello.get('version')} bundle {str(hello.get('bundle'))[:12]}, "
                      f"devbox is {release.version()} bundle {bootstrap.bundle_hash()[:12]}; "
                      'run devbox env bootstrap for the target or set auto_bootstrap: true', file=sys.stderr)
        protocol = hello.get('protocol', 1)  # helpers before protocol 2 sent only {'version': 1}
        if protocol not in release.SUPPORTED_PROTOCOLS:
            await self.close()
            raise ValueError(f'Target helper speaks protocol {protocol}; this devbox supports '
                             f'{" and ".join(map(str, sorted(release.SUPPORTED_PROTOCOLS)))}. '
                             'Run devbox env bootstrap for the target.')
        self.features = frozenset(hello.get('features') or ())
        self.version = hello.get('version')
        self.pi_extension = hello.get('pi_extension')
        self.pi_bridge = hello.get('pi_bridge')

    async def call(self, data, timeout=15):
        """One request/response on the control connection, bounded by TIMEOUT overall
        (waiting for the lock included). A timed-out exchange leaves an answer owed on
        the pipe, so the connection is dropped instead of read out of step."""
        try:
            return await asyncio.wait_for(self._call(data), timeout)
        except asyncio.TimeoutError:
            if self.proc and self.proc.returncode is None:
                self.proc.kill()
            raise RuntimeError('Target did not answer %s within %ds' % (data.get('operation'), timeout)) from None

    async def _call(self, data):
        async with self.lock:
            if not self.proc or self.proc.returncode is not None:
                raise RuntimeError('Target control connection is offline; reconnect explicitly')
            self.proc.stdin.write(json.dumps(data).encode() + b'\n')
            await self.proc.stdin.drain()
            line = await self.proc.stdout.readline()
            if not line:
                raise RuntimeError('Target control connection closed')
            result = json.loads(line)
            if 'error' in result:
                raise ValueError(result['error'])
            return result

    async def close(self):
        if self.proc and self.proc.returncode is None:
            self.proc.terminate()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.proc.wait(), 3)
            if self.proc.returncode is None:
                self.proc.kill()
                await self.proc.wait()


# The provider fields a gateway entry keeps for a session on a provider (Runtime._record_provider).
PROVIDER_ENTRY = ('provider', 'base_url', 'key_ref', 'model', 'small_model')


# The keys that say which host or cluster a target is; path and auto_bootstrap can change without moving it.
TARGET_IDENTITY = {'ssh': ('host',), 'kubernetes': ('context', 'namespace', 'selector', 'container')}


def _identity(config):
    keys = ('type', *TARGET_IDENTITY.get(config.get('type'), ()))
    return {key: config[key] for key in keys if config.get(key) is not None}


def _require_ref_support(remote, spec):
    """An older helper reads a `keychain:` reference in the provider record as a malformed one."""
    if spec['key_ref'].startswith('keychain:') and 'keychain-ref' not in remote.features:
        raise HelperTooOld('The helper on %s cannot run a provider whose key is in the Keychain; update the target '
                           'helper (devbox env bootstrap)' % spec['environment'])


def _require_own_path(remote, environment, uses_own_path):
    """An older helper reads and saves a key under devbox's own path with the user's login, or on the user's path."""
    if uses_own_path and 'provider-own-path' not in remote.features:
        raise HelperTooOld("the helper on %s can't use devbox's own path for provider keys; update the target helper "
                           '(devbox env bootstrap %s)' % (environment, environment))


def _uses_own_path(args):
    """Whether a provider-key request needs devbox's own path: anything but a check of other references."""
    if args.get('action') == 'check':
        return any(providers.is_own(ref) for ref in args['refs'])
    return bool(args.get('provider_path'))


def _new_panes(link, workflow):
    """The pane layout Settings gives a new session with parent LINK ("" for none) and WORKFLOW."""
    return pane_layouts.spec_for(settings_registry.get('sessions.layouts'), pane_layouts.kind_of(link, workflow))


def _session_panes(old, panes, restoring):
    """The layout of the session ensure() is making. An entry keeps what it was created with: one from before
    layouts were recorded keeps none, so it stays as it was. A new one gets PANES, else the hand-started layout."""
    if old:
        return old.get('panes')
    return None if restoring else panes or _new_panes('', None)


def _same_target(recorded, configured):
    """Whether RECORDED (a session's resolved target) is still the host or cluster CONFIGURED names,
    a missing value counting as a value. Resolving only adds keys such as the Kubernetes pod."""
    keys = TARGET_IDENTITY.get(configured.get('type'), ())
    return recorded.get('type') == configured.get('type') and all(recorded.get(k) == configured.get(k) for k in keys)


def _target_key(config):
    """What tells the host or cluster CONFIG names from others, as a dict key."""
    return (config.get('type'), *(config.get(k) for k in TARGET_IDENTITY.get(config.get('type'), ())))


def _step(name, ok, detail):
    return {'step': name, 'ok': ok, 'detail': detail}


PYTHON_MINIMUM = (3, 10)
# What the helper's hello says when the target lacks a prerequisite Bootstrap would not install either.
PREREQUISITE_ERRORS = ('Missing dependencies', 'devbox needs 3.10')


async def _python_version(config):
    out = await environments.run(environments.transport(config, environments.with_path(
        config, ['python3', '-c', 'import sys; print(sys.version.split()[0])'])), timeout=20)
    return out.decode(errors='replace').strip()


def _python_too_old(version):
    """Whether VERSION ('3.8.10', maybe with a suffix like '3.13.0rc1') is below the minimum the helper runs on."""
    parts = []
    for piece in version.split('.')[:2]:
        digits = ''.join(itertools.takewhile(str.isdigit, piece))
        parts.append(int(digits) if digits else 0)
    return tuple(parts) < PYTHON_MINIMUM


async def _zellij_missing(config):
    """Whether the target has no zellij. Asked directly because, without a helper, no hello can say so."""
    out = await environments.run(environments.transport(config, environments.with_path(
        config, ['sh', '-c', 'if command -v zellij >/dev/null 2>&1; then echo present; else echo missing; fi'])),
        timeout=20)
    if out.strip() == b'missing':
        return True
    if out.strip() == b'present':
        return False
    raise ValueError('Unexpected zellij check result')


async def _helper_step(config):
    """(step, needs_bootstrap): whether the target's helper answers and is the one this gateway would
    install. A target missing zellij or a new enough Python is not fixed by Bootstrap, so it says so."""
    remote = Remote(config)
    try:
        hello = await remote._open()
    except (RuntimeError, OSError, ValueError, asyncio.TimeoutError) as exc:
        if any(marker in str(exc) for marker in PREREQUISITE_ERRORS):
            return _step('Helper', False, 'The target lacks a prerequisite (%s); install it, Bootstrap cannot' % exc), False
        try:
            missing = await _zellij_missing(config)
        except (RuntimeError, OSError, ValueError, asyncio.TimeoutError) as probe_exc:
            return _step('Helper', False, 'Could not check zellij on the target (%s)' % probe_exc), False
        if missing:
            return _step('Helper', False, 'The target lacks a prerequisite (zellij); install it, Bootstrap cannot'), False
        return _step('Helper', False, 'No working helper (%s); Bootstrap installs it' % exc), True
    finally:
        with contextlib.suppress(Exception):
            await remote.close()
    if hello.get('version') != release.version() or hello.get('bundle') != bootstrap.bundle_hash():
        return _step('Helper', False, 'Helper is release %s, the gateway is %s; Bootstrap updates it'
                     % (hello.get('version'), release.version())), True
    return _step('Helper', True, 'Release %s, same as the gateway' % hello.get('version')), False


class TargetOffline(RuntimeError):
    """A user action for a remote session whose target isn't connected. Never queued:
    an answer that waits is stale by the time it arrives."""


class HelperTooOld(RuntimeError):
    """The target's helper doesn't name the feature a user action needs."""


def pi_helper_problem(remote, environment, action):
    """Why REMOTE cannot ACTION with Pi, or "". A helper must announce Pi and the extension and bridge
    versions this devbox bundles, so an older helper refuses a Pi launch instead of receiving unknown input."""
    if 'pi' not in remote.features:
        return ('The helper on %s cannot %s; update the target helper (devbox env bootstrap)'
                % (environment, action))
    if (getattr(remote, 'pi_extension', None) != pi_install.EXTENSION_VERSION
            or getattr(remote, 'pi_bridge', None) != pi_install.BRIDGE_VERSION):
        return ('The helper on %s has an older Pi bridge; update the target helper (devbox env bootstrap)'
                % environment)
    return ''


class Refused(Exception):
    """An agent asked for something its place in the tree or the settings don't allow (HTTP 403)."""


JOURNAL_CHUNK = 7900  # characters of a plan per journal entry: the field holds 8000, less the "[i/n] " marker


def _append_audit(name, audit, result):
    """A user_action in NAME's log; a failed write is printed, never raised, so the other copy still goes."""
    try:
        events.append(name, 'user_action', **audit, result=result)
    except (OSError, ValueError) as exc:
        print('Could not audit %s on %s: %s' % (audit.get('action'), name, exc), flush=True)


def _answer_target(child, prompt_id):
    """CHILD:PANE for the audit, with `?` for a malformed id: the checks refuse it, but only after the
    setting and the ancestry, and the refusal is still logged."""
    try:
        return '%s:%s' % (child, prompt_answer.pane_of(prompt_id))
    except ValueError:
        return '%s:?' % child


def _no_zellij_session(exc):
    """Whether deleting a zellij session failed only because there was none: it had already exited."""
    return isinstance(exc, RuntimeError) and re.search(r'Session: ".*" not found', str(exc)) is not None


def _chunks(text, size):
    return [text[i:i + size] for i in range(0, len(text), size)] or ['']


def _refused_line(name, result):
    """The log line for an answer that wasn't delivered. RESULT can come from a target's helper, which
    is not trusted and may be older, so only known words and numbers are printed: never its `reason`,
    which can quote the question."""
    kind, code, size = result.get('prompt_type'), result.get('code'), result.get('size')
    return 'Answer refused in %s: type=%s code=%s size=%s' % (
        name, kind if kind in agent_state.PROMPT_TYPES else 'unknown',
        code if isinstance(code, str) and code in prompt_templates.CODES else 'unknown',
        '%dx%d' % tuple(size) if _is_size(size) else 'unknown')


def _is_size(value):
    return isinstance(value, list) and len(value) == 2 and all(type(n) is int and 0 < n < 10000 for n in value)


def _printed_dotfiles(info):
    """What `devbox dotfiles status` prints from INFO, and no more: the installer's output and the checkout's path
    stay on the gateway."""
    printed = {key: info[key] for key in ('text', 'files', 'file_count', 'checked_at') if key in info}
    if info.get('running'):
        printed['running'] = {'step': info['running']['step']}
    elif info.get('last'):
        printed['last'] = {key: info['last'][key] for key in ('kind', 'message')}
    return printed


class Runtime:
    RESTORE_BACKOFF = (15, 30, 60, 120, 375)  # seconds between remote restore tries (~10 min)
    REUSE_TIMEOUT = 5  # seconds a new session's start waits for the folder of the ended one whose name it takes
    ARCHIVE_RETRY = 300  # seconds between two sends of a target's pending archives, however many sessions connect
    RELAY_TIMEOUT = 90  # seconds one relayed request may run; the client gives up after 30
    # What agents may ask for, over the Unix socket or relayed from a remote target.
    # User actions (answering prompts, typing as the user) are never in this list; prompt-answer is
    # the one opt-in exception, for a PM's descendants' plans (delegated_answer).
    OPERATIONS = ('open', 'forward', 'auth-register', 'doctor', 'spawn', 'kill', 'wait',
                  'msg-send', 'msg-config', 'msg-who', 'events', 'notes', 'membership', 'prompts', 'widget', 'session-set',
                  'prompt-answer', 'wait-ci', 'watch', 'board', 'succeed', 'attention', 'models', 'merge-ok',
                  'dotfiles-status', 'stats')  # reads: a dotfiles sync runs the user's code, so only the page starts one
    # Characters of a relayed stats report. It reaches the helper inside one request line, and a line over
    # the helper's 2 MB limit drops the session's connection.
    STATS_RELAY_LIMIT = 500_000
    # The one answer an agent may give: an ancestor approving a descendant's plan, while
    # pm.approve_child_plans is on (delegated_answer). Every other answer stays the user's.
    DELEGATED_CHOICES = ('yes_auto', 'yes_manual', 'feedback')
    USER_ACTION_TIMEOUT = 60  # seconds for the helper's claim, look and type
    USER_ACTION_LABELS = {'answer': 'answer prompts', 'input': 'type input', 'bao-token': 'store the OpenBao or Vault token',
                          'gh-token': 'store the GitHub login'}

    def __init__(self):
        self.targets = environments.load()
        self.default_environment = environments.default_name(self.targets)
        self.started_at = time.time()  # a PM's first digest covers its children's events since then
        self.path = Path(store.state_dir()) / 'runtime.json'
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.sessions = json.loads(self.path.read_text()) if self.path.exists() else {}
        self._deferred = set()
        self._restore_tasks = {}
        # Connected when the last server stopped (or died): recreated by restore().
        self.to_restore = [n for n, e in self.sessions.items()
                           if e.get('restore') or e.get('restore_pending') or e.get('connection') == 'connected']
        for entry in self.sessions.values():
            entry['connection'] = 'stopped'
            entry['restore'] = False
            entry.pop('restore_status', None)
            entry.pop('restore_pending', None)
        with contextlib.suppress(OSError, ValueError):
            store.stamp_legacy_links(self.sessions)  # uids, and parent_uid on links made before they existed
        self._record_uids()
        self.membership_requests = {}  # id -> pending adoption request; the user alone accepts one
        self.succeeding = set()  # sessions handing over to a successor (succession.succeed) until they end
        self.killing = set()  # sessions whose kill is under way: nothing may reattach them
        self.children = {}
        self.terminal_bases = {}  # session -> the base path its ttyd serves under
        self.local_watch = False  # whether the local Zellij has `zellij watch`, asked at each session start
        self.remotes = {}
        self.remote_states = {}
        self.remote_fetched = {}  # session -> time.monotonic() of its last snapshot
        self.spooled_telemetry = {}  # session -> counters its helper returned, counted on the next status tick
        self.git_reads = git_info.GitReads()
        self._hook_tasks = {}  # session -> its running mirror task
        self._hook_reads = {}  # session -> its mirror_for thread, kept until it finishes so a timeout never stacks another
        self._hook_uids = {}  # session -> its uid, allocated before the first hook mirror
        self._hook_sent = {}  # session -> the hook-state mirror text last sent to its target
        self._meta_sent = {}  # session -> the meta.json text last mirrored to its target
        self._archive_sent = {}  # _target_key -> time.monotonic() when its pending archives were last sent
        self.responses = {}
        self._relay_tasks = {}  # request id -> task running that relayed request
        self._notice_tasks = set()  # widget notices to item adders, sent after the write returns
        self.forwards = {}
        self.lock = asyncio.Lock()
        self.spawning = 0  # spawns under way; the auto-update waits for them
        self.browser = Browser()
        self._ci_wait_task = None
        self._watch_task = None
        self._spend_task = None
        self.dotfiles = dotfiles.Dotfiles()
        self._dotfiles_task = None
        self.pr_events = pr_events.PrEvents()
        self._release_task = None
        self.hub = status_hub.StatusHub(self)
        self.browser.on_link = self.hub.publish_link
        self.notifier = notify.Notifier(on_attention=self.hub.publish_attention)
        self.auto_actions = auto_actions.AutoActions()
        self.auth_relay = auth_relay.AuthRelay()
        self.save()

    def _record_uids(self):
        """A terminal address names a session by uid. Entries saved before they held one get it here, so a
        session that is not restarted yet is still known by its address."""
        for name, entry in self.sessions.items():
            with contextlib.suppress(OSError, ValueError):
                entry['uid'] = store.ensure_uid(name)

    def session_of_uid(self, uid):
        """(name, entry) of the session with UID, or (None, None) when none has it. No UID names no session,
        whichever entries lack one."""
        return next(((n, v) for n, v in self.sessions.items() if uid and v.get('uid') == uid), (None, None))

    def save(self):
        store._atomic_write(str(self.path), json.dumps(self.sessions, indent=2))
        store._atomic_write(str(self.path.parent / 'sessions.json'),
                            json.dumps({n: v['port'] for n, v in self.sessions.items()}))

    async def ensure(self, name, target='local', cwd='', restoring=False, expect_target=None, panes=None):
        if not (store.valid_name(name) if restoring else store.valid_new_name(name)):
            raise ValueError('Invalid session or environment')
        async with self.lock:
            if target not in self.targets:  # under the lock, so a DELETE of the environment cannot slip in after
                raise ValueError('Invalid session or environment')
            if expect_target is not None and not _same_target(expect_target, self.targets[target]):
                raise ValueError('Its environment was retargeted; kill the session and start a new one')  # checked under the lock, so an edit cannot slip in after
            old = self.sessions.get(name)
            if old and self.children.get(name) and self.children[name].returncode is None:
                if old['connection'] == 'connected':
                    return old
                raise ValueError('Disconnect the existing terminal before reconnecting')
            panes = _session_panes(old, panes, restoring)
            config = await environments.resolve(self.targets[target])
            if config['type'] == 'local':
                cwd = cwd or settings_registry.get('general.workspace')
                if not os.path.isabs(cwd) or not os.path.isdir(cwd):
                    raise ValueError('Working directory does not exist')
                await asyncio.to_thread(child_session.trust_under_roots, cwd)
            else:
                remote = Remote(config)
                try:
                    await remote.connect()
                    cwd = (await remote.call({'operation': 'check', 'cwd': cwd, 'fallback': restoring}))['cwd']
                except BaseException:
                    await remote.close()
                    raise
                previous = self.remotes.pop(name, None)
                if previous:
                    await previous.close()
                self.remotes[name] = remote
                self._meta_sent.pop(name, None)
                self._hook_sent.pop(name, None)
                self._hook_uids.pop(name, None)
                await self._archive_reused(name, remote, config)  # before the meta, which makes the folder NAME's
                self._archive_due_later(remote, config)
                with contextlib.suppress(Exception):  # the poll retries it
                    store.ensure_uid(name, create=True)  # a kill archives the target's folder by the uid in this meta
                    await self.sync_meta(name)
                    await self.sync_hook_state(name, remote)  # before the agent resumes, so its SessionStart has it
                await self._send_panes(name, remote, panes)  # before anything there creates the session
                recorded = (old or {}).get('provider')
                if old or restoring:  # a new spawn makes its zellij itself; reconnect and restore resume it first
                    await self._ensure_remote_session(name, remote, cwd, recorded, target, strict=restoring)
            recorded = old['port'] if old else None
            if recorded:
                await terminal_ports.wait_free(recorded)
            port = terminal_ports.first_free(recorded, self._ports_of_others(name))
            uid = store.ensure_uid(name, create=True)  # before any agent runs: hooks never make the session folder
            entry = {'name': name, 'uid': uid, 'environment': target, 'cwd': cwd, 'port': port,
                     'target': config, 'connection': 'starting', 'started_at': time.time(),
                     **{k: old[k] for k in ('provider', spend_watch.TOLD) if old and old.get(k)},
                     **({'panes': panes} if panes else {})}
            self.sessions[name] = entry
            self.save()
            if config['type'] == 'local' and panes:
                agent_state.write_panes(name, panes)
            if config['type'] == 'local':
                self.local_watch = await asyncio.to_thread(child_session.can_watch)
            try:
                await self._start_terminal(name, entry)
                entry['connection'] = 'connected'
                self.save()
                return entry
            except BaseException:
                await self.disconnect(name)
                entry['connection'] = 'failed'
                self.save()
                raise

    def _ports_of_others(self, name):
        """The ports NAME may not take: those other sessions have on record."""
        return {v['port'] for n, v in self.sessions.items() if n != name}

    async def _start_terminal(self, name, entry):
        """Start NAME's ttyd and wait until it answers. Another program can take the port between the check
        and ttyd's bind: then try the next free one."""
        tried = set()
        while not await self._run_ttyd(name, entry['port']):
            tried.add(entry['port'])
            port = terminal_ports.first_free(None, self._ports_of_others(name) | tried)
            entry['port'] = port
            self.save()

    async def _run_ttyd(self, name, port):
        """True once NAME's own ttyd answers on PORT, False when it lost the port to another program."""
        base = self.terminal_bases[name] = terminal_ports.new_base(port)
        # -a: the gateway opens a terminal read-only with ?arg=watch. It drops any `arg` a browser sends.
        # -d 1, errors only: ttyd's notices and warnings print the base path into the gateway's log.
        command = [os.environ.get('DEVBOX_TTYD', 'ttyd'), '-d', '1', '-W', '-a', '-i', '127.0.0.1', '-p', str(port),
                   '-b', base, *ttyd_client_options(), sys.executable, str(ROOT / 'terminal.py'), name]
        proc = await asyncio.create_subprocess_exec(*command, stdout=asyncio.subprocess.DEVNULL)
        self.children[name] = proc
        deadline = asyncio.get_running_loop().time() + TERMINAL_START_SECONDS
        while asyncio.get_running_loop().time() < deadline:
            if proc.returncode is not None:
                return _lost_port(port)
            if await terminal_ports.answers(port, base):
                return True
            await asyncio.sleep(.1)
        raise RuntimeError('Terminal startup timed out')

    def terminal_base(self, name):
        """The path NAME's ttyd serves under, where the gateway sends what arrives at /s/<uid>."""
        return self.terminal_bases.get(name) or '/s/%d' % (self.sessions[name]['port'] - terminal_ports.FIRST)

    @staticmethod
    async def _send_panes(name, remote, panes):
        """Record NAME's pane layout on its target. A helper from before pane-layout keeps three panes, and a
        failure never stops the session."""
        if not panes or 'pane-layout' not in remote.features:
            return
        try:
            await remote.call({'operation': 'panes', 'session': name, 'panes': panes})
        except Exception as exc:
            print('Could not send the pane layout of %s to its target: %s' % (name, exc), flush=True)

    async def _ensure_remote_session(self, name, remote, cwd, recorded=None, environment=None, strict=False):
        """Recreate NAME's zellij on its target without a viewer, resuming its agent, on RECORDED, the provider
        in the gateway's entry, when the helper can take it (see _provider_session).

        A helper from before the ensure-session operation answers 'Unknown remote
        operation'; then the viewer's attach creates the session, as it always did.
        Outside a restore a failed create is logged only, so the terminal still connects;
        STRICT raises instead, so automatic restore retries rather than leaving no zellij.
        """
        request = {'operation': 'ensure-session', 'session': name, 'cwd': cwd}
        try:
            if 'provider-session' in remote.features:
                request['provider_session'] = await self._provider_session(recorded, environment, remote)
            await remote.call(request, timeout=45)
        except Exception as exc:
            if 'Unknown remote operation' in str(exc):
                return
            if strict:
                raise
            print('Could not recreate remote session %s on its target: %s' % (name, exc), flush=True)

    async def restore(self):
        """Bring back every session that was connected before the restart.

        Local sessions get their zellij recreated here (resuming the last
        conversation when there is one). Remote targets are reattached: ensure()
        reopens the control connection, has the helper recreate the session's zellij
        detached with the resume layout (a live one is kept), then reopens the terminal,
        whose attach just joins it. An unreachable
        target stays disconnected with a restore_status and is retried in the
        background (RESTORE_BACKOFF), so it never delays local sessions.
        """
        self._rebuild_history()
        names, self.to_restore = self.to_restore, []
        for name in names:
            entry = self.sessions.get(name)
            if not entry or entry['target']['type'] != 'local':
                continue
            try:
                cwd = str(child_session.existing_dir(entry['cwd'])[1])  # a removed worktree must not block restore
                await self.ensure(name, entry['environment'], cwd)
                await asyncio.to_thread(child_session.restore_session, name, cwd)
            except Exception as exc:
                print('Could not restore session %s: %s' % (name, exc), flush=True)
        for name in names:
            entry = self.sessions.get(name)
            if entry and entry['target']['type'] != 'local':
                self._restore_tasks[name] = asyncio.create_task(self._restore_remote(name))

    def reattach(self, name):
        """Start the startup restore path for a remote session whose transport failed.

        Used when the workers pod (or any remote target) goes away under a
        connected session: ensure() re-resolves the environment, so a new pod
        is found. Never blocks the caller; one retry task per session.
        """
        task = self._restore_tasks.get(name)
        entry = self.sessions.get(name)
        if name in self.killing:
            return
        if entry and entry['target']['type'] != 'local' and not (task and not task.done()):
            self._restore_tasks[name] = asyncio.create_task(self._restore_remote(name))

    def can_watch(self, name):
        """Whether NAME's terminal can be opened read-only."""
        entry = self.sessions.get(name)
        if not entry:
            return False
        if entry['target']['type'] == 'local':
            return self.local_watch
        return name in self.remotes and 'watch' in self.remotes[name].features

    def cancel_restore(self, name):
        """Stop automatic reattach for a session the user disconnected or ended."""
        task = self._restore_tasks.pop(name, None)
        if task and not task.done():
            task.cancel()
        entry = self.sessions.get(name)
        if entry:
            entry.pop('restore_pending', None)

    async def _restore_remote(self, name):
        """Reattach one remote session, retrying with bounded backoff."""
        self.sessions[name]['restore_pending'] = True
        for attempt in range(len(self.RESTORE_BACKOFF) + 1):
            entry = self.sessions.get(name)  # ensure() replaces the entry dict
            if not entry or entry['connection'] == 'connected':
                return  # killed or reconnected by hand meanwhile
            try:
                await self.ensure(name, entry['environment'], entry['cwd'], restoring=True)
                return  # the fresh entry carries no restore_status
            except Exception as exc:
                entry = self.sessions.get(name)
                if not entry:
                    return
                last = attempt == len(self.RESTORE_BACKOFF)
                entry['connection'] = 'disconnected'
                entry['restore_status'] = ('Target unreachable (%s); gave up after %d tries, use Reconnect' % (exc, attempt + 1)
                                           if last else 'Target unreachable (%s); retrying (%d/%d)'
                                           % (exc, attempt + 1, len(self.RESTORE_BACKOFF) + 1))
                print('Could not restore remote session %s: %s' % (name, entry['restore_status']), flush=True)
                if last:
                    entry.pop('restore_pending', None)
                self.save()
                if last:
                    return
                await asyncio.sleep(self.RESTORE_BACKOFF[attempt])

    async def close_forwards(self, name):
        for ident, item in list(self.forwards.items()):
            if item['session'] == name:
                item['server'].close()
                await item['server'].wait_closed()
                for task in list(item['tasks']):
                    task.cancel()
                await asyncio.gather(*item['tasks'], return_exceptions=True)
                del self.forwards[ident]

    async def disconnect(self, name):
        proc = self.children.pop(name, None)
        if proc and proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), 5)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
        remote = self.remotes.pop(name, None)
        if remote:
            await remote.close()
        await self.close_forwards(name)
        if name in self.sessions:  # a concurrent kill may have ended it meanwhile
            self.sessions[name]['connection'] = 'disconnected'
            self.save()

    async def _session_target(self, entry):
        """The target ENTRY's session runs on: its environment's current configuration (resolved afresh)
        while that still names the same target, else the configuration recorded when it connected, so a
        retargeted environment never makes us act on a same-named session of the new host."""
        configured = self.targets.get(entry['environment'])
        if configured is not None and _same_target(entry['target'], configured):
            return await environments.resolve(configured)
        return entry['target']

    async def _open_target(self, entry):
        """A fresh connection to the target of ENTRY, a session that is not connected."""
        remote = Remote(await self._session_target(entry))
        try:
            await remote.connect()
        except BaseException:
            await self._close_quietly(remote)
            raise
        return remote

    @staticmethod
    async def _close_quietly(remote):
        with contextlib.suppress(Exception):
            await remote.close()

    async def _end_zellij(self, name, entry):
        """Delete NAME's zellij session where it runs. A hung or failing zellij or helper is only logged, so the
        kill's own cleanup always runs. Returns the connection to the target for the kill to go on with and
        close, None for a local session or an unreachable target."""
        remote = None
        try:
            if entry['target']['type'] == 'local':
                await environments.run(['zellij', 'delete-session', '-f', name])
            else:
                remote = self.remotes.get(name) or await self._open_target(entry)
                await remote.call({'operation': 'kill', 'session': name})
        except Exception as exc:
            if not _no_zellij_session(exc):
                self._warn_zellij_left(name, exc)
        except BaseException:  # cancelled: the session stays, and so does its own connection
            if remote and remote is not self.remotes.get(name):
                await self._close_quietly(remote)
            raise
        return remote

    def _warn_zellij_left(self, name, exc):
        print('Kill: the Zellij session of %s may still be running: %s' % (name, exc), flush=True)

    async def kill(self, name, by=None, heir=None, end_zellij=True):
        """End NAME and archive its folder. HEIR, its successor from a hand-over, takes what would go to
        NAME's nearest live ancestor: any child still linked to NAME, open Needs-me items, and the
        messages nobody read. END_ZELLIJ False removes only devbox's own record of NAME."""
        heir = heir if heir in self.sessions else None
        for shell in store.shells(name):  # a PM's scratch shells end with it
            if shell in self.sessions:
                await self.kill(shell)
        self.killing.add(name)
        try:
            await self._end_session(name, by, heir, end_zellij)
        finally:
            self.killing.discard(name)

    async def _end_session(self, name, by, heir, end_zellij):
        """kill's own work on NAME, once its shells are gone and nothing can reattach it."""
        self.cancel_restore(name)
        entry = self.sessions[name]
        last_state = self.status(name)['state']  # before the agent processes and folder go away
        facts = self._history_facts(name, entry)  # before its children move and its PRs leave the hub
        remote = await self._end_zellij(name, entry) if end_zellij else None
        if remote:
            self.remotes.pop(name, None)  # kept open past the disconnect, for the archive on the target
        pending = []
        try:
            pending = await self._clean_up_ended(name, by, heir, last_state, facts, archive_on_target=end_zellij)
        finally:
            if remote:
                self._archive_later(remote, pending, heir)

    async def _clean_up_ended(self, name, by, heir, last_state, facts, archive_on_target):
        """The gateway's own part of a kill, which nothing on the target can hold up. Returns the target_archive
        entries noted for the target. ARCHIVE_ON_TARGET False leaves the target's folder: a Zellij session that
        may not be ours has a folder that may not be either."""
        entry, pending = self.sessions[name], []
        await self.disconnect(name)
        self._rehome_children(name, heir)
        self.sessions.pop(name)
        with contextlib.suppress(OSError):  # best effort: drop_stale ends them anyway
            ci_waits.drop_session(name)
        self.membership_requests = {i: r for i, r in self.membership_requests.items() if name not in (r['child'], r['parent'])}
        self.responses.pop(name, None)
        self._log_child_ended(name, last_state, by)
        if archive_on_target and entry['target']['type'] != 'local':
            pending = self._note_target_folder(name, entry['target'])  # its uid is in the folder that moves next
        folder = Path(store.session_dir(name))
        if folder.exists():
            archive = folder.parent / '.archive'
            archive.mkdir(exist_ok=True)
            destination = archive / f'{name}-{time.time_ns()}'
            self._hand_up_widgets(name, destination, heir)
            unread = self._take_unread(name) if heir else []
            folder.rename(destination)
            self._index_ended(name, destination, facts)
        else:
            unread = []
        self.save()
        if unread:
            self._forward_later(unread, name, heir)
        return pending

    def _note_target_folder(self, name, target):
        """Record that NAME's folder on TARGET is to be archived. Returns the entries made; never stops a kill."""
        try:
            uid = store.read_meta(name)['uid']
            return [target_archive.add(name, uid, target)] if uid else []
        except (OSError, ValueError) as exc:
            print('Could not note the folder of %s on its target: %s' % (name, exc), flush=True)
            return []

    def _archive_later(self, remote, entries, heir=None):
        """Archive ENTRIES over REMOTE, the connection the kill left open, then close it. HEIR first gets the
        unread messages there. Runs once the kill has finished: a slow target must not hold it up."""
        async def archive():
            try:
                if heir:
                    await self._forward_helper_unread(remote, entries, heir)  # before the folder moves
                await self._archive_ended(remote, entries)
            finally:
                await self._close_quietly(remote)
        self._defer(archive())

    async def _forward_helper_unread(self, remote, entries, heir):
        """Forward to HEIR what the ended sessions of ENTRIES left unread in the helper's inbox. Best effort:
        what cannot be forwarded is logged, and the archive goes on."""
        for ended in entries:
            await self._forward_helper_inbox(remote, ended['name'], ended['uid'], heir)

    async def _forward_helper_inbox(self, remote, name, uid, heir):
        left = None  # unread on the target; unknown until the helper has answered
        try:
            async for records, left in message_router.remote_unread(remote, name, uid):
                await self._forward_page(records, name, heir)
        except Exception as exc:  # the helper may have marked a page read whose reply was lost
            print('Could not read the unread messages of %s on its target (%s unread there before this try); '
                  'some may be marked read and not forwarded: %s'
                  % (name, 'an unknown number' if left is None else left, exc), flush=True)
        else:
            if left:
                print('Stopped reading the messages of %s with %d still unread on its target' % (name, left), flush=True)

    async def _forward_page(self, records, name, heir):
        """Forward RECORDS, which the helper has already marked read, and log how many did not get through."""
        sent = 0
        try:
            sent = await message_router.forward(self, records, name, heir)
        finally:
            if sent < len(records):
                print('%d unread messages of %s were marked read on its target but not forwarded to %s'
                      % (len(records) - sent, name, heir), flush=True)

    def _defer(self, work):
        task = asyncio.get_running_loop().create_task(work)
        self._deferred.add(task)
        task.add_done_callback(self._deferred.discard)

    async def _archive_reused(self, name, remote, config):
        """Archive the folder an ended session named NAME left on the target, before a new NAME writes there. Best
        effort: after REUSE_TIMEOUT the start goes on. The new uid then takes the folder over, so the entry goes too."""
        reused = [e for e in target_archive.due(config, _same_target) if e['name'] == name]
        if not reused:
            return
        if 'archive' in remote.features:
            try:
                await asyncio.wait_for(self._archive_apart(config, reused), self.REUSE_TIMEOUT)
            except Exception as exc:
                print('%s starts in the folder an ended session left on its target: %s' % (name, exc), flush=True)
        self._forget_pending(reused)

    @staticmethod
    def _forget_pending(entries):
        try:
            target_archive.settle(entries, [])
        except OSError as exc:  # harmless: the helper finds another uid there
            print('Could not update the folders to archive on targets: %s' % exc, flush=True)

    def _archive_due_later(self, remote, config):
        """Send the target its pending archives in the background, now that REMOTE shows it is reachable. After a
        restart every session reconnects at once, so only the first within ARCHIVE_RETRY sends them."""
        key, now = _target_key(config), time.monotonic()
        entries = target_archive.due(config, _same_target)
        recent = now - self._archive_sent.get(key, float('-inf')) < self.ARCHIVE_RETRY
        if not entries or recent or 'archive' not in remote.features:
            return
        self._archive_sent[key] = now
        self._defer(self._archive_apart(config, entries))

    async def _archive_apart(self, config, entries):
        """Archive ENTRIES over a connection of its own: a call that times out drops its connection, which must
        never be a session's."""
        remote = Remote(config)
        try:
            await remote.connect()
            await self._archive_ended(remote, entries)
        except Exception as exc:
            print('Could not archive ended sessions on their target yet: %s' % exc, flush=True)
        finally:
            await self._close_quietly(remote)

    async def _archive_ended(self, remote, entries):
        """Have the helper behind REMOTE archive the folders of ENTRIES. Best effort: what fails, what still has
        a running Zellij session, or what an older helper cannot do stays pending."""
        if not entries or 'archive' not in remote.features:
            return
        try:
            answer = await remote.call({'operation': 'archive', 'sessions': [
                {'session': e['name'], 'uid': e['uid']} for e in entries]})
            target_archive.settle(entries, answer['failed'])
        except Exception as exc:
            print('Could not archive ended sessions on their target yet: %s' % exc, flush=True)

    def _history_facts(self, name, entry):
        """What the history index needs of NAME that its archive folder does not keep: its PRs and resolved
        work item from the hub, whether it has children, and when it started. None for a scratch shell, or
        when they cannot be read; never stops a kill."""
        try:
            meta = store.read_meta(name)
            if meta['kind'] == 'shell':
                return None
            prs = self.hub.pr_list(name)
            work = work_items.resolve(meta.get('work_item'), (prs or [None])[0], self.hub.branch(name))
            return {'meta': meta, 'prs': prs, 'work_item': work, 'had_children': bool(store.children(name)),
                    'started_at': entry.get('started_at')}
        except Exception as exc:
            print('Could not read the history of %s: %s' % (name, exc), flush=True)
            return None

    def _index_ended(self, name, folder, facts):
        """Add NAME, just archived at FOLDER, to the history index. Best effort: rebuild() indexes a folder
        whose entry failed on the next start, so a failure never stops a kill."""
        if facts is None:
            return
        try:
            history.record(history.from_folder(str(folder), name, facts['meta'], facts['work_item'], facts['prs'],
                                               facts['had_children'], facts['started_at']))
        except Exception as exc:
            print('Could not index the history of %s: %s' % (name, exc), flush=True)

    def _take_unread(self, name):
        """NAME's unread and queued messages, read before its folder is archived; never stops a kill."""
        try:
            return message_router.take_undelivered(name)
        except (OSError, ValueError) as exc:
            print('Could not read the unread messages of %s: %s' % (name, exc), flush=True)
            return []

    def _rebuild_history(self):
        """Index the archives that have no history entry yet, off the event loop, once per start."""
        async def rebuild():
            try:
                await asyncio.to_thread(history.rebuild)
            except Exception as exc:
                print('Could not rebuild the history index: %s' % exc, flush=True)
        task = asyncio.get_running_loop().create_task(rebuild())
        self._deferred.add(task)
        task.add_done_callback(self._deferred.discard)

    def _flush_stats_later(self):
        """Write the status hub's tick meter to the stats folder, off the event loop and in a task of its own."""
        async def flush():
            try:
                await asyncio.to_thread(self.hub.meter.flush)
            except Exception as exc:
                print('Could not save the tick stats: %s' % exc, flush=True)
        task = asyncio.get_running_loop().create_task(flush())
        self._deferred.add(task)
        task.add_done_callback(self._deferred.discard)

    def _forward_later(self, records, name, heir):
        """Deliver NAME's unread messages to HEIR after the kill has finished: a remote HEIR's delivery
        is a network call that must not hold the kill up."""
        task = asyncio.get_running_loop().create_task(message_router.forward(self, records, name, heir))
        self._deferred.add(task)
        task.add_done_callback(self._deferred.discard)

    def _live_ancestor(self, name):
        """NAME's nearest ancestor that is still a live session, or None."""
        return next((a for a in store.ancestors(name) if a in self.sessions), None)

    def _rehome_children(self, name, heir=None):
        """NAME's live children move under HEIR when given, else under NAME's nearest live ancestor, which a kill
        never refuses, even past the spawn limit. With neither their links just stop resolving once NAME's folder
        goes, and they log `parent_gone`. The remote mirrors are left to the poll, so a dead target cannot hold up the kill."""
        link = heir or self._live_ancestor_link(name)
        live_children = [c for c in store.children(name) if c in self.sessions and c != heir]
        for child in live_children:
            self._rehome_child(child, name, link, via='succession' if heir else 'kill')

    def _live_ancestor_link(self, name):
        try:
            return store.link_to_live_ancestor(name, self.sessions)
        except (OSError, ValueError) as exc:  # a kill goes on; the children fall back to parent_gone
            print('Could not find the live ancestor of %s: %s' % (name, exc), flush=True)
            return None

    def _rehome_child(self, child, name, link, via='kill'):
        """Link CHILD to LINK (or log parent_gone with no link); True when it moved."""
        if link is None:
            with contextlib.suppress(OSError, ValueError):
                events.append(child, 'membership', action='parent_gone', child=child, parent=name, actor='system', via='kill')
            return False
        try:
            store.set_parent(child, link)
        except (OSError, ValueError, store.InvalidMeta) as exc:
            print('Could not re-parent %s to %s: %s' % (child, link, exc), flush=True)
            return False
        ancestor = link.partition(':')[0]
        self._log_membership('reparented', child, ancestor, 'system', via, **{'from': name, 'to': ancestor})
        return True

    def _hand_up_widgets(self, name, archive, heir=None):
        """Run the widgets' on_end: open hand_up items move to HEIR, else to NAME's nearest live ancestor. Never stops a kill."""
        try:
            ancestor = heir or self._live_ancestor(name)
            if ancestor is not None:
                widgets.hand_up(name, ancestor, str(archive))
        except Exception as exc:  # the records stay in the archive either way
            print('Could not hand %s widgets up: %s' % (name, exc), flush=True)

    def _log_child_ended(self, name, state, by=None):
        """Record in the parent's event log that its child NAME was killed, with its last state and PR (or None)."""
        try:
            meta = store.read_meta(name)
            parent = meta['parent'].partition(':')[0]
            if parent and meta['kind'] != 'shell' and store.link_valid(meta):
                events.append(parent, 'child_ended', child=name, child_uid=store.ensure_uid(name), state=state, by=by,
                              pr=pr_watcher.pr_for(name))
                messages.start_digest(parent, self.started_at)  # the PM reports this ending even with no child left
        except (OSError, ValueError) as exc:
            print('Could not log child_ended for %s: %s' % (name, exc), flush=True)

    def _finished_children(self, caller):
        """Live children of CALLER that are done or idle with no unread urgent messages."""
        return [c for c in store.children(caller) if c in self.sessions
                and self.status(c)['state'] in ('done', 'idle')
                and not (self.sessions[c]['target']['type'] == 'local' and messages.pending(c, None, urgent_only=True))]

    def _descendants(self, caller):
        found, queue = set(), [caller]
        while queue:
            for child in store.children(queue.pop()):
                if child not in found and child != caller:
                    found.add(child)
                    queue.append(child)
        return found

    async def kill_sessions(self, caller, args, restricted=True):
        """End sessions on behalf of CALLER. The restrictions live here, where the
        caller is known: ending yourself needs `self`, and RESTRICTED (every agent
        path: the control socket and the remote relay; only the authenticated
        HTTP API is unrestricted) limits targets to the caller's descendants and
        itself. A guard against mistakes, not a boundary against a hostile agent.
        With `dry_run` nothing is ended and the resolved list is returned."""
        names = list(dict.fromkeys(args.get('names') or []))
        if args.get('children'):
            names += [c for c in self._finished_children(caller) if c not in names]
        if not names:
            raise ValueError('Name a session to end, or use --children with finished children')
        own = self._descendants(caller)
        for target in names:
            if target not in self.sessions:
                raise ValueError(f'Unknown session: {target}')
            if target == caller:
                if not args.get('self'):
                    raise ValueError(f'{target} is the calling session; pass --self to end it')
            elif restricted and target not in own:
                raise ValueError(f'{target} is not a child of {caller}; you can only end your own children and yourself')
        if args.get('dry_run'):
            return {'would_end': names}
        ended = []
        for target in [n for n in names if n != caller]:
            await self.kill(target, by=caller if restricted else 'user')
            ended.append(target)
        if caller in names:
            # reply first: ending the caller also ends the agent waiting on this answer
            loop = asyncio.get_running_loop()
            loop.call_later(args.get('delay', 1), self._end_later, caller)
            ended.append(caller)
        return {'ended': ended}

    WAIT_STATES = ('done', 'idle', 'waiting', 'working', 'ended')
    WAIT_SLICE_MAX = 20

    async def wait_sessions(self, caller, args, restricted=True):
        """Block up to one slice (at most WAIT_SLICE_MAX seconds) until every named
        session is in `state`; 'ended' means the session is gone. Returns
        {reached, states, unknown}. A slice, not the whole wait: the remote relay
        gives a request 30 seconds, so the client re-asks until its own deadline
        and passes `continuing` so a session that ended meanwhile is not 'unknown'.
        RESTRICTED limits targets to the caller's descendants, like kill."""
        names = list(dict.fromkeys(args.get('names') or []))
        state = args.get('state')
        if not names:
            raise ValueError('Name a session to wait for')
        if state not in self.WAIT_STATES:
            raise ValueError('state must be one of: ' + ', '.join(self.WAIT_STATES))
        continuing = bool(args.get('continuing'))
        unknown = [n for n in names if n not in self.sessions] if not continuing else []
        if unknown:
            return {'reached': False, 'states': {}, 'unknown': unknown}
        own = self._descendants(caller)
        for target in names:
            if target == caller:
                raise ValueError(f'{target} is the calling session; it cannot wait for itself')
            if restricted and target not in own and target in self.sessions:
                raise ValueError(f'{target} is not a child of {caller}; you can only wait for your own children')
        limit = min(max(float(args.get('timeout', self.WAIT_SLICE_MAX)), 0), self.WAIT_SLICE_MAX)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + limit
        while True:
            states = {n: self.status(n)['state'] if n in self.sessions else 'ended' for n in names}
            reached = all(v == state for v in states.values())
            if reached or loop.time() >= deadline:
                return {'reached': reached, 'states': states, 'unknown': []}
            await asyncio.sleep(min(1, max(deadline - loop.time(), 0)))

    def _end_later(self, name):
        task = asyncio.get_running_loop().create_task(self.kill(name))
        self._deferred.add(task)
        task.add_done_callback(self._deferred.discard)

    def status(self, name):
        entry = self.sessions[name]
        proc = self.children.get(name)
        if proc and proc.returncode is not None:
            entry['connection'] = 'disconnected'
        if entry['target']['type'] == 'local':
            # The hub's copy from the last tick; computed here before a session's first tick,
            # or when the hub has not ticked for a while.
            cached = self.hub.status(name) if self.hub.fresh else None
            result = cached or {**agent_state.session_status(name), 'unread': messages.unread_count(name)}
        else:
            result = self.remote_states.get(name, {'state': 'unavailable', 'agents': []})
            result = {**result, 'unread': result.get('unread', 0) + message_router.queued_count(name)}
            result = self._with_hub_usage(name, result)
        return {**status_hub.public_status(result), 'connection': entry['connection'], 'ci_wait': self.hub.ci_wait(name)}

    async def git_status(self, name):
        """The git state where session NAME's active agent is (git_status.read), from the session's recorded
        target. Raises TargetOffline, HelperTooOld or git_status.GitError."""
        entry = self.sessions[name]
        key = (name, store.read_meta(name).get('uid'), entry['cwd'])
        if entry['target']['type'] == 'local':
            return await self.git_reads.local(key, self.status(name), entry['cwd'])
        self._require_git_helper(name, entry)
        try:
            return await self.git_reads.remote(key, entry['target'], name, entry['cwd'])
        except git_status.GitError:
            raise
        except (RuntimeError, OSError, ValueError, asyncio.TimeoutError) as exc:
            raise TargetOffline('target offline: %s' % (str(exc).strip() or 'timed out')) from exc

    def _require_git_helper(self, name, entry):
        remote = self.remotes.get(name)
        if remote is None or entry['connection'] != 'connected':
            raise TargetOffline('target offline')
        if 'git-status' not in remote.features:
            raise HelperTooOld('The helper on this target cannot read git status; update the target helper '
                               '(devbox env bootstrap)')

    def _with_hub_usage(self, name, result):
        """RESULT of remote session NAME with the hub's usage, which has the gateway's context levels and the
        provider's window and prices. The helper's own stands before a tick and when the hub is behind."""
        cached = self.hub.status(name) if self.hub.fresh else None
        if not (result.get('usage') and cached and cached.get('usage')):
            return result
        return {**result, 'usage': cached['usage']}

    async def adopt(self, child, parent, pane=None, actor='user', via='dashboard'):
        """Link CHILD under PARENT (moving it when it has another parent). Raises ValueError when refused."""
        for name in (child, parent):
            if name not in self.sessions:
                raise ValueError(f'Unknown session: {name}')
        if child == parent:
            raise ValueError('A session cannot adopt itself')
        if store.read_meta(child)['kind'] == 'shell':
            raise ValueError('A scratch shell belongs to its own session')
        if store.would_cycle(child, parent):
            raise ValueError(f'{child} is an ancestor of {parent}; that would make a loop')
        meta = store.read_meta(child)
        previous = store.parent_session(meta) if store.link_valid(meta) else ''
        if previous != parent:
            self._check_spawn_limit(parent)
        link = self._parent_link(parent, pane)
        store.set_parent(child, link)
        for name in (child, parent):
            await self.sync_meta(name)
        self._log_membership('adopt', child, parent, actor, via, previous=previous)
        self.membership_requests = {i: r for i, r in self.membership_requests.items() if r['child'] != child}
        return {'child': child, 'parent': link}

    async def detach(self, child, actor='user', via='dashboard'):
        if child not in self.sessions:
            raise ValueError(f'Unknown session: {child}')
        meta = store.read_meta(child)
        parent = store.parent_session(meta)
        if not parent or meta['kind'] == 'shell':
            raise ValueError(f'{child} has no parent to detach from')
        store.clear_parent(child)
        await self.sync_meta(child)
        self._log_membership('detach', child, parent, actor, via)
        return {'child': child, 'parent': ''}

    async def agent_membership(self, caller, args):
        """`devbox adopt` and `devbox detach` from an agent. Only the caller's own power over itself changes
        directly (adopt itself under a parent, detach itself); a PM adopting a child files a request.
        Detaching a child you parent is allowed: it only removes power."""
        action, other = args.get('action'), args.get('session') or ''
        if action == 'adopt':
            if args.get('parent'):
                return await self.adopt(caller, args['parent'], actor=caller, via='agent')
            if not other:
                raise ValueError('Name a session to adopt, or pass --parent PM to join one')
            request = self.request_adoption(other, caller, 'parent')
            return {'requested': request['id'], 'child': other, 'parent': caller}
        if action == 'detach':
            target = other or caller
            meta = store.read_meta(target) if target in self.sessions else None
            if meta is None:
                raise ValueError(f'Unknown session: {target}')
            if target != caller and not (store.link_valid(meta) and store.parent_session(meta) == caller):
                raise ValueError(f'{target} is not a child of {caller}')
            return await self.detach(target, actor=caller, via='agent')
        raise ValueError('Unknown membership action')

    def request_adoption(self, child, parent, direction):
        """File a request only the user can accept. DIRECTION is who asked: 'parent' (a PM wants CHILD) or 'child'."""
        for name in (child, parent):
            if name not in self.sessions:
                raise ValueError(f'Unknown session: {name}')
        if child == parent or store.would_cycle(child, parent):
            raise ValueError('That adoption would make a loop')
        for request in self.membership_requests.values():
            if (request['child'], request['parent']) == (child, parent):
                return request
        request = {'id': uuid.uuid4().hex[:8], 'child': child, 'parent': parent, 'direction': direction,
                   'created_at': time.time()}
        self.membership_requests[request['id']] = request
        self._log_membership('request', child, parent, direction, 'agent')
        return request

    async def answer_request(self, request_id, accept):
        request = self.membership_requests.get(request_id)
        if not request:
            raise ValueError('Unknown or already handled request')
        if accept:
            result = await self.adopt(request['child'], request['parent'])
        else:
            result = {'declined': True}
            self.membership_requests.pop(request_id, None)
            self._log_membership('decline', request['child'], request['parent'], 'user', 'dashboard')
        return result

    @staticmethod
    def _log_membership(action, child, parent, actor, via, **fields):
        for name in dict.fromkeys((child, parent)):
            try:
                events.append(name, 'membership', action=action, child=child, parent=parent, actor=actor, via=via, **fields)
            except (OSError, ValueError) as exc:
                print('Could not log %s on %s: %s' % (action, name, exc), flush=True)

    async def sync_meta(self, name):
        """Mirror NAME's meta.json to its remote target, where the helper's own msg and hooks read it.
        The gateway's copy is the source of truth; the poll repeats this after every change."""
        remote = self.remotes.get(name)
        if not remote:
            return
        meta = store.read_meta(name)
        text = json.dumps(meta, sort_keys=True)
        if self._meta_sent.get(name) != text:
            await remote.call({'operation': 'meta', 'session': name, 'meta': meta})
            self._meta_sent[name] = text

    HOOK_PREP_TIMEOUT = 3  # seconds the mirror's widget reads may take before this poll goes on without it

    def start_hook_sync(self, name, remote):
        """Run NAME's mirror in the background, one at a time, so a slow read or write never holds up the
        poll or any session's status. (A write past Remote.call's timeout still drops the connection, as
        any hung helper call does; the next connect resends the mirror.)"""
        task = self._hook_tasks.get(name)
        if task is None or task.done():
            self._hook_tasks[name] = asyncio.create_task(self.sync_hook_state(name, remote))

    def _mirror_read(self, name):
        """A new `mirror_for` thread for NAME, or None while its last one still runs. A timeout cancels only
        the asyncio wrapper, never the thread, so the thread is the unit kept to one per session."""
        last = self._hook_reads.get(name)
        if last is not None and not last.done():
            return None
        if last is not None and not last.cancelled():
            last.exception()  # retrieved, so a failed read that nobody awaited is not logged as lost
        read = self._hook_reads[name] = asyncio.ensure_future(asyncio.to_thread(hook_context.mirror_for, name))
        return read

    async def sync_hook_state(self, name, remote):
        """Mirror NAME's status, Needs-me items and resolved [hooks] settings to a helper that names
        `hook-state`, where its hooks read them. Sent only when changed; a failure waits for the next poll."""
        if 'hook-state' not in remote.features:
            return
        try:
            if self.remotes.get(name) is not remote:  # ended or replaced; a new session's remote is set before it is registered
                return
            if name not in self._hook_uids:  # once per connection: ensure_uid takes the session lock
                self._hook_uids[name] = store.ensure_uid(name, create=True)  # no await since the check: a kill can't interleave
            read = self._mirror_read(name)
            if read is None:  # an earlier read is still blocked, e.g. on a widget lock
                return
            await asyncio.wait({read}, timeout=self.HOOK_PREP_TIMEOUT)
            if not read.done():
                raise asyncio.TimeoutError('widget reads still running')
            mirror = read.result()
            if mirror is None or self.remotes.get(name) is not remote:
                return
            text = json.dumps(mirror, sort_keys=True)
            if self._hook_sent.get(name) != text:
                await remote.call({'operation': 'hook-state', 'session': name, 'mirror': {**mirror, 'now': time.time()}})
                self._hook_sent[name] = text
        except (RuntimeError, ValueError, OSError, asyncio.TimeoutError) as exc:  # optional: must not drop a healthy relay
            print('Hook state for %s not mirrored: %s' % (name, exc), flush=True)

    async def ack(self, name):
        """The session page viewed a done session. With "Clear done when I view it" (attention.ack_on_view) on,
        the done is cleared as before; off, the session is only marked seen and keeps its attention."""
        if settings_registry.get('attention.ack_on_view'):
            return await self.ack_done(name)
        with contextlib.suppress(RuntimeError):  # no status yet: nothing to mark
            self.attention_command_now(name, {'action': 'seen'})
        return self.status(name)

    async def ack_done(self, name):
        """Mark every pane's done as handled, so the session reads as idle."""
        if self.sessions[name]['target']['type'] == 'local':
            agent_state.ack_done(name)
            self.hub.forget(name)
        elif name in self.remotes:
            await self.remotes[name].call({'operation': 'ack', 'session': name})
            for agent in self.remote_states.get(name, {}).get('agents', []):
                if agent['state'] == 'done':
                    agent['acked'] = True
            self.remote_states[name]['state'] = 'idle' if all(a.get('acked') or a['state'] == 'idle'
                for a in self.remote_states[name]['agents']) else self.remote_states[name]['state']
        return self.status(name)

    async def spawn(self, parent, args, check_limit=True, provider=None, panes=None):
        """Start a child session for `parent` (None for a top-level spawn). A successor skips the
        spawn limit (CHECK_LIMIT false): the session it replaces frees its place, and passes PROVIDER, the record
        of the provider it carries on with, and PANES, its pane layout. Neither comes from ARGS, which an agent
        writes."""
        requested = time.time()
        environment = args.get('environment') or self._default_environment(parent)
        provider = provider or self._spawn_provider(args, environment)
        args, provider = await self._with_picked_model(args, provider, environment)
        spec = child_session.plan(args, provider)
        spend_warning = ''
        if provider:
            provider, spend_warning = await asyncio.gather(
                self._with_model_context(provider, spec['model'], environment),
                self._check_spending_limit(provider, environment, refuse=check_limit))
        spec['autocompact'] = child_session.provider_window(
            child_session.autocompact_for(spec['workflow'], provider), provider)
        link = self._parent_link(parent, args.get('pane'))
        if check_limit:
            self._check_spawn_limit(parent)
        spec['environment'] = environment
        key = await self._provider_key(provider, environment) if provider else None
        name = spec['name'] or child_session.child_name(parent, set(self.sessions))
        if name in self.sessions:
            raise ValueError('Session already exists')
        worktree = None
        self.spawning += 1
        try:
            cwd, worktree = await self._spawn_cwd(parent, spec, args.get('origin_cwd', ''))
            await self.ensure(name, spec['environment'], cwd, panes=panes or _new_panes(link, spec['workflow']))
            self._record_provider(name, spec)
            self._record_launch(name, spec)
            self._mark_spawn(name, requested)
            if spec.get('issue'):
                store.update_meta(name, {'work_item': spec['issue']})
            if spec.get('workflow'):
                store.update_attention(name, lambda r: {**r, 'workflow': spec['workflow']})
            if link:
                store.set_parent(name, link)
            settings = {k: True for k in store.BOOL_META_KEYS if spec.get(k)}
            if settings:
                store.update_meta(name, settings)
            if link or spec.get('issue') or settings:
                await self.sync_meta(name)
            await self._start_agent(name, spec, child_session.child_prompt(spec['prompt'], link, spec.get('workflow')), key)
        except BaseException as exc:
            await self._discard_spawn(name, parent, worktree, end_zellij=not child_session.left_zellij_alone(exc))
            raise
        finally:
            self.spawning -= 1
        result = {'name': name, 'url': self._session_url(name), 'parent': link,
                  'cwd': self.sessions[name]['cwd'], 'environment': spec['environment'],
                  **({'provider': spec['provider'], 'model': spec['model']} if provider else {})}
        warnings = child_session.provider_warnings(args, provider, spec['autocompact'])
        warnings += [w for w in [spend_warning, await self._agent_warning(name, spec)] if w]
        return {**result, 'warning': '; '.join(warnings)} if warnings else result

    def _spawn_provider(self, args, environment):
        """The provider a new session runs on: the one the spawn names, else ENVIRONMENT's default_provider, else
        None for the Claude plan. Never the parent's: a child starts on what its parent picks for it."""
        named = args.get('provider') or ''
        if named == providers.PLAN:
            return None
        if (args.get('agent') or 'claude') != 'claude':
            if named:
                raise ValueError('--provider runs Claude Code sessions only; leave it out for codex or pi')
            return None
        ident = named or (self.targets.get(environment) or {}).get('default_provider')
        return child_session.registry_provider(ident) if ident else None

    async def _with_picked_model(self, args, provider, environment):
        """ARGS and PROVIDER with a real model id in place of `auto`, the one asked for or the provider's default, so
        everything after this sees an ordinary model. A ValueError when none can be picked: never the Claude plan
        instead. Without a small_model in Settings, the small model follows the pick."""
        if (args.get('model') or (provider or {}).get('model')) != providers.AUTO:
            return args, provider
        if not provider:
            raise ValueError('--model auto needs a model provider; pass --provider')
        ident = provider['provider']
        config = providers.load().get(ident) or {}
        choice = await self.model_choice(ident, config, environment)
        if not choice['pick']:
            raise ValueError('Could not pick a model on provider %s: %s' % (ident, choice['reason']))
        return {**args, 'model': choice['pick']}, {**provider, 'small_model': config.get('small_model') or ''}

    async def model_choice(self, ident, config, environment):
        """What `--model auto` picks now on provider IDENT (Settings entry CONFIG) for ENVIRONMENT, and the candidates
        (model_choice.choose)."""
        if not providers.can_choose(config):
            return model_choice.choose({'models': []}, config, {})
        listed, account = await asyncio.gather(
            provider_models.list_models(ident, login_remote=self.login_remote(), target=self.model_target(config, environment)),
            self._account_models(ident, config, environment))
        return model_choice.choose(listed, config, account)

    async def _account_models(self, ident, config, environment):
        """The models provider IDENT's account can use (account_models.usable). As for its spend, the key must not go to
        the gateway's own localhost when the provider is on a remote environment's."""
        if self.model_target(config, environment):
            return {'error': "its URL is on %s's localhost" % environment}
        return await account_models.usable(ident, config, self._key_helper(config, 'provider-account-models'))

    async def model_candidates(self, name, args):
        """The `models` operation: model_choice for the provider ARGS name, or the one session NAME would get."""
        environment = args.get('environment') or self._default_environment(name)
        if environment not in self.targets:
            raise ValueError('Unknown environment %s' % environment)
        ident = args.get('provider') or self._choosing_provider(environment)
        config = providers.load().get(ident)
        if config is None:
            raise ValueError('Unknown provider %s; add it in Settings, Providers' % ident)
        return {'provider': ident, 'environment': environment, **await self.model_choice(ident, config, environment)}

    def _choosing_provider(self, environment):
        """The provider to list models of when none is named: ENVIRONMENT's default if devbox can pick on it, else the
        only one it can pick on."""
        able = sorted(ident for ident, config in providers.load().items() if providers.can_choose(config))
        default = self.targets[environment].get('default_provider')
        if default in able:
            return default
        if len(able) == 1:
            return able[0]
        raise ValueError('Pass --provider, one of: %s' % ', '.join(able) if able
                         else 'No provider has a model list with prices and scores; add OpenRouter in Settings, Providers')

    async def _check_spending_limit(self, provider, environment, refuse):
        """The warning a spawn on PROVIDER carries about its spending limit, '' for none. A ValueError once the limit
        is reached, unless REFUSE is false: a successor carries on work in progress. Never a hard cap: spawns made
        together can all pass, and a running session can go past it."""
        ident = provider['provider']
        config = providers.load().get(ident) or {}
        spend = await self.provider_spend(ident, config, environment)
        if spend and spend['level'] == 'reached' and refuse:
            raise ValueError(provider_spend.message(ident, config, spend))
        return provider_spend.message(ident, config, spend)

    async def provider_spend(self, ident, config, environment=None):
        """What provider IDENT (Settings entry CONFIG) has spent of its limit (provider_spend.status), or None
        without a limit. ENVIRONMENT is where the session starts: a provider on a remote one's localhost isn't
        reachable from here, and its key must not go to the gateway's own localhost."""
        if not provider_spend.limited(config):
            return None
        if self.model_target(config, environment):
            return provider_spend.unreadable(config, "its URL is on %s's localhost" % environment)
        return await provider_spend.status(ident, config, self._key_helper(config, 'provider-spend'))

    def _key_helper(self, config, operation):
        """The provider_spend.Helper that runs OPERATION with a bao: key whose login lives on a remote environment;
        None when the gateway can read the key itself. The operation's helper feature has the same name."""
        environment = self.login_remote()
        if not environment or not (config.get('key') or '').startswith('bao:'):
            return None

        async def ask(request, timeout):
            async with self._target_helper(environment, shared=False) as remote:
                if operation not in remote.features:
                    raise HelperTooOld('the helper on %s cannot read it; update the target helper '
                                       '(devbox env bootstrap %s)' % (environment, environment))
                _require_own_path(remote, environment, providers.is_own(config['key']))
                return await remote.call({'operation': operation, 'bao': secrets_config.for_helper(), **request}, timeout=timeout)
        return provider_spend.Helper(environment, ask)

    # Seconds a spawn waits for the provider's model list; past that it compacts by the Settings context alone.
    MODEL_CONTEXT_TIMEOUT = 5

    async def _with_model_context(self, provider, model, environment):
        """PROVIDER with MODEL's context from the provider's model list, when it lists one: the smaller of that and
        the Settings context, since a conversation past either one fails. Best effort: an unreadable list keeps
        PROVIDER as it is."""
        try:
            config = providers.load().get(provider['provider']) or {}
            listed = await provider_models.context_of(provider['provider'], model, self.MODEL_CONTEXT_TIMEOUT,
                                                      self.login_remote(), self.model_target(config, environment))
        except Exception as exc:  # the spawn goes ahead on the Settings context
            print('spawn: model list of %s: %s' % (provider['provider'], exc), flush=True)
            return provider
        if not listed:
            return provider
        return {**provider, 'context': min(listed, provider.get('context') or listed)}

    async def _provider_key(self, provider, environment):
        """PROVIDER's key for a session on ENVIRONMENT, read here before anything is made; None when that
        environment's helper reads it: a bao: key whose login lives there. A failure names the reference, never a key."""
        if provider['key_ref'].startswith('bao:') and self.login_remote():
            if self.login_remote() == environment:
                return None
            raise ValueError('%s: the %s login lives on %s, where a session on %s cannot read it'
                             % (provider['key_ref'], secrets_config.label(), self.login_remote(), environment))
        try:
            return await asyncio.to_thread(child_session.provider_key, provider)
        except key_ref.KeyRefError as exc:
            raise ValueError(str(exc)) from None

    def _record_provider(self, name, spec):
        """Keep the provider NAME runs on in the gateway's own entry: a remote session's spawn.json is on its
        target, where its agent can write it, so succession and ensure-session read this instead."""
        if spec.get('provider'):
            self.sessions[name]['provider'] = {k: spec[k] for k in PROVIDER_ENTRY}
            self.save()

    @staticmethod
    def _record_launch(name, spec):
        """Keep what NAME was launched with for the stats. Only the stats read it, so a failure is logged and the
        spawn goes on."""
        try:
            store.write_launch(name, spec)
        except OSError as exc:
            print('spawn: could not record the launch of %s: %s' % (name, exc), flush=True)

    def _provider_request(self, remote, spec, key):
        """What a helper needs beside a spawn on SPEC's provider: KEY, or the OpenBao or Vault server to read it
        with when the login lives there (KEY None). A helper that can't take it is refused, so a provider
        session never starts on the target's Claude login."""
        if not spec.get('provider'):
            return {}
        if 'provider-session' not in remote.features:
            raise HelperTooOld('The helper on %s cannot run sessions on a model provider; update the target helper '
                               '(devbox env bootstrap)' % spec['environment'])
        _require_ref_support(remote, spec)
        _require_own_path(remote, spec['environment'], key is None and providers.is_own(spec['key_ref']))
        return {'key': key} if key is not None else {'bao': secrets_config.for_helper()}

    async def _provider_session(self, recorded, environment, remote):
        """What a helper's ensure-session resumes a session on: RECORDED, the provider in the gateway's entry,
        checked against Settings again, with its key, or why not, so the helper starts no agent. {'provider':
        None} for the plan, so the helper never takes a provider from the record its agent can write."""
        if not recorded:
            return {'provider': None}
        try:
            provider = child_session.provider_of(recorded)
            key = await self._provider_key(provider, environment)
            _require_own_path(remote, environment, key is None and providers.is_own(provider['key_ref']))
        except (ValueError, HelperTooOld) as exc:
            return {'provider': recorded, 'failure': str(exc)}
        record = {k: provider[k] for k in PROVIDER_ENTRY}
        return {'provider': record, **({'key': key} if key is not None else {'bao': secrets_config.for_helper()})}

    def _mark_spawn(self, name, requested):
        """Let a local session's first SessionStart time the spawn. A remote helper's hooks don't get the mark."""
        if self.sessions[name]['target']['type'] == 'local':
            with contextlib.suppress(OSError, ValueError):
                hook_context.mark_spawn(name, requested)

    async def _agent_warning(self, name, spec):
        """A warning when a local Codex child will likely fail to authenticate; None otherwise, and on any doubt.
        Never refuses: a provider with its own API key works without `codex login`."""
        entry = self.sessions.get(name) or {}
        if spec.get('agent') != 'codex' or (entry.get('target') or {}).get('type') != 'local':
            return None
        with contextlib.suppress(Exception):
            login = await asyncio.to_thread(diagnostics.codex_login)
            if login['checked'] and not login['logged_in']:
                return ('codex reports no login (%s); the child may fail to authenticate. '
                        'Run `codex login status` to check, `devbox doctor` shows it too.' % (login['detail'] or 'no detail'))
        return None

    async def open_shell(self, parent):
        """A plain shell session in PARENT's environment and directory, named PARENT-sh<n>."""
        if parent not in self.sessions:
            raise ValueError('Unknown session')
        entry = self.sessions[parent]
        n = next(i for i in range(1, 1000) if f'{parent}-sh{i}' not in self.sessions)
        name = f'{parent}-sh{n}'
        if not store.valid_name(name):
            raise ValueError('The session name is too long to add a shell')
        await self.ensure(name, entry['environment'], entry['cwd'])
        try:
            store.update_meta(name, {'kind': 'shell'})
            store.set_parent(name, parent)
            await self.sync_meta(name)
        except BaseException:
            await self.kill(name)
            raise
        return {'name': name, 'parent': parent, 'kind': 'shell', 'port': self.sessions[name]['port'],
                'cwd': self.sessions[name]['cwd'], 'environment': entry['environment']}

    @staticmethod
    def _parent_link(parent, pane):
        if not parent:
            return ''
        return parent + (':' + str(pane) if str(pane or '').isdigit() else '')

    def _check_spawn_limit(self, parent):
        limit = spawn_limit()
        live = [c for c in store.children(parent) if c in self.sessions] if parent else []
        if parent and limit > 0 and len(live) >= limit:
            raise ValueError('%s already has %d child sessions (limit %d, from DEVBOX_SPAWN_LIMIT or [spawn] limit in the devbox config); '
                             'end one first' % (parent, len(live), limit))

    def on_recorded_target(self, name):
        """Whether NAME's environment still names the host or cluster NAME runs on (not retargeted since)."""
        configured = self.targets.get(self.sessions[name]['environment'])
        return configured is not None and _same_target(self.sessions[name]['target'], configured)

    def _default_environment(self, parent):
        return self.sessions[parent]['environment'] if parent in self.sessions else self.default_environment

    async def _spawn_cwd(self, parent, spec, origin_cwd):
        """Resolve the child's directory; returns (cwd, created worktree path or None)."""
        if not spec['worktree']:
            return spec['cwd'], None
        if not parent or self.sessions[parent]['environment'] != spec['environment']:
            raise ValueError('--worktree needs the child in the same environment as the session that spawns it')
        if self.sessions[parent]['target']['type'] != 'local' and parent not in self.remotes:
            raise ValueError('Reconnect the target before spawning into it')
        if not _same_target(self.sessions[parent]['target'], self.targets[spec['environment']]):
            raise ValueError('The environment now points elsewhere than %s is connected to; reconnect %s before spawning with --worktree'
                             % (parent, parent))
        origin = origin_cwd or self.sessions[parent]['cwd']
        if self.sessions[parent]['target']['type'] == 'local':
            path = await asyncio.to_thread(child_session.create_worktree, origin, spec['worktree'])
        else:
            path = (await self.remotes[parent].call({'operation': 'worktree', 'cwd': origin, 'branch': spec['worktree']}))['path']
            if not _same_target(self.sessions[parent]['target'], self.targets[spec['environment']]):
                raise ValueError('The environment was retargeted while the worktree was made; run the spawn again')
        return path, path

    async def _start_agent(self, name, spec, prompt, key=None):
        entry = self.sessions[name]
        if entry['target']['type'] == 'local':
            await asyncio.to_thread(child_session.start_agent, name, entry['cwd'], spec, prompt, key)
        else:
            remote = self.remotes[name]
            problem = pi_helper_problem(remote, spec.get('environment') or name, 'start Pi') if spec.get('agent') == 'pi' else ''
            if problem:
                raise HelperTooOld(problem)
            await remote.call({'operation': 'spawn', 'session': name, 'cwd': entry['cwd'], 'spec': spec,
                               'prompt': prompt, **self._provider_request(remote, spec, key)}, timeout=30)

    async def _discard_spawn(self, name, parent, worktree, end_zellij=True):
        """Undo a half-made spawn: the session if it got far enough, and the worktree we created. END_ZELLIJ is
        False when the spawn was refused because a Zellij session of that name may not be ours."""
        if name in self.sessions:
            with contextlib.suppress(Exception):
                await self.kill(name, by=parent, end_zellij=end_zellij)  # the PM's own cleanup: not an ending to wake it for
        if worktree and parent in self.sessions and self.sessions[parent]['target']['type'] == 'local':
            await asyncio.to_thread(child_session.remove_worktree, self.sessions[parent]['cwd'], worktree)

    @staticmethod
    def _session_url(name):
        return store.public_view_url(name) or 'http://localhost:' + os.environ.get('DEVBOX_PORT', '7680') + '/view/' + name

    async def operation(self, name, operation, args, restricted=True):
        if name not in self.sessions:
            raise ValueError('Unknown session')
        if operation not in self.OPERATIONS:
            raise ValueError('Unknown operation')
        if operation == 'doctor':
            report = await self.remotes[name].call({'operation': 'doctor'}) if name in self.remotes else {}
            return {**report, 'session': name, 'environment': self.sessions[name]['environment'], **self.status(name),
                    'github': github_health.summary()}
        if operation == 'dotfiles-status':
            return _printed_dotfiles(await self.dotfiles_summary(args.get('refresh')))
        if operation == 'stats':
            return await self._relayed_stats(args)
        if operation == 'open':
            return await self.browser.open(name, args['url'], args.get('target', settings_registry.get('general.open_target')))
        if operation == 'forward':
            return await self.forward(name, args['port'])
        if operation == 'auth-register':
            self.auth_relay.register(name, args.get('port'), args.get('url'))
            return {'ok': True}
        if operation == 'spawn':
            return await self.spawn(name, args)
        if operation == 'models':
            return await self.model_candidates(name, args)
        if operation == 'kill':
            return await self.kill_sessions(name, args, restricted)
        if operation == 'wait':
            return await self.wait_sessions(name, args, restricted)
        if operation == 'msg-send':
            return await message_router.send(self, name, args)
        if operation == 'msg-config':
            return message_router.config(self, name, args)
        if operation == 'events':
            return {'events': events.read(name, args.get('type') or None, int(args.get('limit') or events.DEFAULT_LIMIT))}
        if operation == 'prompts':
            return {'prompts': self.child_prompts(name, args.get('child') or None)}
        if operation == 'prompt-answer':
            return await self.delegated_answer(name, args)
        if operation == 'msg-who':
            return message_router.who(self, name, args)
        if operation == 'membership':
            return await self.agent_membership(name, args)
        if operation == 'succeed':
            return await succession.succeed(self, name, args)
        if operation == 'widget':
            return self.widget_command(name, args)
        if operation == 'session-set':
            return await self.session_set(name, args)
        if operation == 'attention':
            return await self.attention_command(name, args)
        if operation == 'wait-ci':
            return self.wait_ci(name, args)
        if operation == 'merge-ok':
            return await pr_watcher.merge_ok(self, name, args)
        if operation == 'watch':
            return await watches.command(self, name, args)
        if operation == 'board':
            return await asyncio.to_thread(board.snapshot, name, self.hub.subtree(name, depth=10), list(self.sessions))
        if operation == 'notes':
            action = args['action']
            if action == 'cat':
                content, version = store.read_notes(name)
                return {'content': content, 'version': version}
            if action == 'handoff':
                return {'handoff': store.read_meta(name)['handoff']}
            if action == 'append':
                store.append_notes(name, args['content'])
            elif action == 'write':
                store.write_notes(name, args['content'])
            else:
                raise ValueError('Unsupported remote notes action')
            return {'ok': True}
        raise ValueError('Unknown operation')

    async def dotfiles_summary(self, refresh):
        """Dotfiles.summary, after a fetch when REFRESH."""
        if refresh:
            await self.dotfiles.check()
        return await self.dotfiles.summary()

    async def stats_report(self, install, since):
        """stats_collector.report for INSTALL and SINCE (None is this install, 7 days), with the install names."""
        found = await asyncio.to_thread(stats_collector.report, install or stats_collector.THIS, since or '7', None,
                                        self.hub.meter)
        found['installs'] = [i['name'] for i in await asyncio.to_thread(stats_collector.installs)]
        return found

    async def _relayed_stats(self, args):
        """The stats report a session on a target gets: the per-day rows only when asked, and never too large."""
        found = await self.stats_report(args.get('install'), args.get('since'))
        if not args.get('days'):
            found.pop('days', None)
        if len(json.dumps(found)) > self.STATS_RELAY_LIMIT:
            raise ValueError('The report is too large to send here; use a shorter --since, or run '
                             'devbox stats --json on the machine that hosts the gateway')
        return found

    async def session_set(self, name, args):
        """Set the caller's title, work item and PR list; returns what is stored."""
        patch = work_items.session_patch(store.read_meta(name), args)
        if patch:
            store.update_meta(name, patch)
            await self.sync_meta(name)
        meta = store.read_meta(name)
        return {'title': meta['title'], 'work_item': meta['work_item'], 'prs': meta['prs'],
                'auto_nudge': meta['auto_nudge'], 'auto_approve_plans': meta['auto_approve_plans']}

    @staticmethod
    def wait_ci(name, args):
        """`devbox wait-ci`: start, list or cancel NAME's CI waits. The PR defaults to the session's own; a cancel
        from a pane cancels only that pane's waits. A new wait is refused while the gateway's gh cannot read GitHub
        until someone acts (logged out, token refused, no gh), since it could only time out."""
        action = args.get('action') or 'add'
        if action not in ('add', 'list', 'cancel'):
            raise ValueError('action must be add, list or cancel')
        if action == 'list':
            return {'waits': ci_waits.listing(name)}
        uid = store.ensure_uid(name, create=True)
        known = pr_watcher.pr_for(name, uid) or next(reversed(store.read_meta(name).get('prs') or []), None)
        ref = ci_waits.parse_ref(args['pr'], known) if args.get('pr') else None
        if action == 'cancel':
            return {'cancelled': ci_waits.cancel(name, ref, args.get('pane'))}
        if not (ref or known):
            raise ValueError('this session has no known PR; give one as owner/repo#N or a PR URL')
        blocked = github_health.blocked()
        if blocked:
            raise ValueError('devbox cannot check CI: ' + github_health.advice(blocked))
        return {'wait': ci_waits.add(name, ref or known, args.get('timeout'), args.get('pane'), uid)}

    def widget_command(self, caller, args):
        """`devbox widget` for CALLER: list, get, set or patch a widget of CALLER or of a descendant.
        A get with scope=subtree reads the target and its live descendants together."""
        target = args.get('session') or caller
        self._check_widget_access(caller, target)
        action, widget = args.get('action'), args.get('widget')
        if action == 'list':
            return widgets.listing(target)
        by = widgets.actor(caller, args.get('pane'), store.ensure_uid(caller, create=True))
        if action == 'get':
            return self.widget_read(target, widget, args.get('scope'), args.get('type') or None, args.get('limit'))
        if action == 'patch':
            result = widgets.patch(target, widget, args.get('ops'), by, args.get('base_rev'))
        elif action == 'set' and widgets.spec(widget).shape == 'text':
            return widgets.set_text(target, widget, args.get('content'), args.get('base_version'))
        elif action == 'set':
            result = widgets.set_items(target, widget, args.get('items'), by, args.get('base_rev'))
        else:
            raise ValueError('action must be list, get, set or patch')
        self.notify_adders(target, widget, result['changes'], by)
        return result

    async def attention_command(self, caller, args):
        """`devbox attention` for CALLER on its own session or a descendant's: dismiss, snooze, seen, unseen or
        workflow. Dismissing a done also clears the done itself, as viewing did before."""
        result = self.attention_command_now(caller, args)
        if result.pop('done_dismissed'):
            try:
                await self.ack_done(result['session'])
            except (RuntimeError, OSError, asyncio.TimeoutError) as exc:  # attention is already cleared
                print('attention: could not clear the done of %s: %s' % (result['session'], exc), flush=True)
        return result

    def attention_command_now(self, caller, args):
        """The attention write itself. Nothing awaits between reading the causes from the hub and the write under
        the session lock, so the check and the act are atomic on the event loop without rt.lock, which ensure()
        holds across a whole session start."""
        target = args.get('session') or caller
        self._check_widget_access(caller, target)
        node = self.hub.nodes.get(target)
        if node is None:
            raise RuntimeError('%s has no status yet; try again in a second' % target)
        now = time.time()
        action, options = args.get('action'), _attention_options(args, now)
        keys = attention.hideable_keys(node, self.hub.attention_context(target, node, store.read_attention(target), now))
        record = store.update_attention(target, lambda r: attention.apply(r, action, keys, now, **options),
                                        args.get('base_rev'))
        below = attention.descendants(target, self.hub.nodes)
        found, _ = attention.block(node, self.hub.attention_context(target, node, record, now), below)
        return {'session': target, 'attention': found,
                'done_dismissed': action == 'dismiss' and any(k.startswith('done:') for k in keys)}

    def widget_read(self, target, widget, scope=None, type=None, limit=None):
        """TARGET's WIDGET, or with SCOPE `subtree` TARGET's and its live descendants' together."""
        if scope not in (None, '', 'session', 'subtree'):
            raise ValueError('scope must be session or subtree')
        if scope == 'subtree':
            return widgets.read_subtree(target, widget, self.sessions, type, widgets.limit_arg(limit))
        return widgets.read(target, widget, type, widgets.limit_arg(limit))

    def notify_adders(self, target, widget, changes, by):
        """Tell each item's adder, by one devbox message of kind update per write, that someone else
        changed or removed its items (a widget with notify_adder only). The messages go out in the
        background, so a slow or offline remote adder never holds up or fails the write."""
        if not widgets.spec(widget).notify_adder:
            return
        notices = self._notices_by_adder(target, widget, changes, by)
        if notices:
            task = asyncio.get_running_loop().create_task(self._send_notices(target, widget, notices, by))
            self._notice_tasks.add(task)
            task.add_done_callback(self._notice_tasks.discard)

    def _notices_by_adder(self, target, widget, changes, by):
        """{(session, pane): [notice line]} for the adders to tell."""
        notices = {}
        for change in changes:
            adder = (change['before'] or {}).get('added_by') or {}
            if change['op'] in ('update', 'remove') and self._should_tell_adder(adder, by):
                key = (adder['session'], adder.get('pane'))
                notices.setdefault(key, []).append(_widget_change_text(target, widget, change, by))
        return notices

    def _should_tell_adder(self, adder, by):
        """An agent adder that still runs (the same session, not a later one with its name), and
        someone other than its own session wrote."""
        session = adder.get('session')
        if session in (None, widgets.USER, by['session']) or session not in self.sessions:
            return False
        return not adder.get('uid') or adder['uid'] == store.ensure_uid(session)

    async def _send_notices(self, target, widget, notices, by):
        for (session, pane), lines in notices.items():
            try:
                await self._tell_adder({'session': session, 'pane': pane}, by, '\n'.join(lines))
            except Exception as exc:  # a lost notice must not fail the write
                print('widget %s/%s: could not tell %s: %s' % (target, widget, session, exc), flush=True)

    async def _tell_adder(self, adder, by, text):
        targets = [(adder['session'], adder.get('pane') or message_router._primary_pane(self, adder['session']))]
        if by['session'] == widgets.USER:
            await message_router.send_as_user(self, targets, 'update', text)
            return
        origin = messages._validated({'session': by['session'], 'pane': by.get('pane')}, 'update', text)
        for session, pane in targets:
            await message_router._route(self, origin, session, pane, 'update', text)

    def _check_widget_access(self, caller, target):
        """An agent reaches its own session's widgets and its descendants', never a sibling's or a parent's."""
        if not store.valid_name(target) or target not in self.sessions:
            raise ValueError('Unknown session: %s' % target)
        if target != caller and caller not in store.ancestors(target):
            raise widgets.AccessDenied('%s may only use its own widgets and its descendants\', and %s is neither'
                                       % (caller, target))

    def child_prompts(self, caller, child=None):
        """{descendant: its pending prompt records} for CALLER's subtree, or only CHILD's. Read-only:
        a PM can see what its children wait on and advise, but answering stays a user action."""
        found = self.hub.subtree(caller, depth=10)
        found.pop(caller, None)
        if child is not None:
            if child not in found:
                raise ValueError('%s is not a child of %s' % (child, caller))
            found = {child: found[child]}
        return {name: node['prompts'] for name, node in found.items() if node['prompts'] or child}

    async def delegated_answer(self, caller, args):
        """`devbox prompts answer`: CALLER answers a descendant's plan prompt on the user's behalf.

        Checked on every path, socket, relay and HTTP alike: the setting is on, the child is CALLER's
        descendant and the prompt is a pending plan. Like kill's descendant check this guards against
        mistakes, not a hostile agent: the socket trusts the caller's name. The answer itself is the
        dashboard's (claim, screen check, typing lock); both logs get a user_action with actor CALLER.
        Delivery is shielded: a relay that gives up still gets the answer audited and journaled."""
        child, prompt_id = args.get('child'), args.get('prompt_id')
        given = {k: args[k] for k in ('choice', 'text') if args.get(k) not in (None, '')}
        audit = {'actor': caller, 'via': 'delegated', 'viewer': None, 'policy': None, 'action': 'answer',
                 'target': _answer_target(child, prompt_id), 'prompt_id': prompt_id,
                 'prompt_type': 'plan', 'choice': given.get('choice'), 'text': given.get('text')}
        try:
            record = self._delegable_plan(caller, child, prompt_id, given)
        except Refused as exc:
            _append_audit(caller, audit, 'refused:' + str(exc)[:200])  # never the child's log: it may be anyone's
            raise
        instances = {name: store.ensure_uid(name, create=True) for name in (child, caller)}
        return await asyncio.shield(self._delegated_delivery(caller, child, record, given, audit, instances))

    def _delegable_plan(self, caller, child, prompt_id, given):
        """CHILD's pending plan record PROMPT_ID, if CALLER may answer it with GIVEN; else Refused."""
        if not settings_registry.get('pm.approve_child_plans'):
            raise Refused('Approving child plans is off; the user turns on pm.approve_child_plans in Settings')
        if child not in self.sessions or child == caller or caller not in store.ancestors(child):
            raise Refused('%s is not a descendant of %s; a PM answers only its own children\'s plans' % (child, caller))
        record = next((p for p in self.hub.subtree(caller, depth=10).get(child, {}).get('prompts', ())
                       if p.get('id') == prompt_id), None)
        if record is None:
            raise Refused('%s has no pending prompt %s' % (child, prompt_id))
        if record.get('type') != 'plan' or given.get('choice') not in self.DELEGATED_CHOICES:
            raise Refused('Only plan prompts, with %s; the user answers %s prompts'
                          % ('/'.join(self.DELEGATED_CHOICES), record.get('type')))
        return record

    async def _delegated_delivery(self, caller, child, record, given, audit, instances):
        """Deliver the answer, then audit it in both sessions and journal a delivered plan in the child."""
        result = await self._delegated_result(child, record['id'], given)
        outcome = result.get('result')
        outcome = outcome if outcome in ('delivered', 'stale', 'busy') else 'failed:' + str(result.get('reason') or 'failed')
        for name in self._same_instances(instances):
            _append_audit(name, audit, outcome)
        if outcome == 'delivered':
            if child in self._same_instances(instances):
                self._journal_plan(caller, child, record, given, instances[caller])
            self.hub.publish_action({'target': audit['target'], 'prompt_id': record['id'], 'result': 'delivered',
                                     'via': 'delegated:' + caller})
        if 'error' in result:
            raise result['error']
        return result

    async def _delegated_result(self, child, prompt_id, given):
        """The answer's result, with a raised error kept under `error` so the audit is still written.
        The typing lease is checked here too: a helper without the `typing` feature never sees it."""
        if store.typing_held(child):
            return {'result': 'busy', 'reason': 'user typing', 'prompt_type': 'plan'}
        try:
            return await self.user_action(child, 'answer', {'prompt_id': prompt_id, 'answer': given})
        except TargetOffline as exc:
            return {'result': 'failed', 'reason': 'offline', 'error': exc}
        except HelperTooOld as exc:
            return {'result': 'failed', 'reason': 'helper', 'error': exc}
        except Exception as exc:
            return {'result': 'failed', 'reason': 'error', 'error': exc}

    def _same_instances(self, instances):
        """The sessions of INSTANCES ({name: uid}) still live as the same session: one that ended during
        the answer must not get its folder back, nor a later session with its name the record."""
        return [name for name, uid in instances.items()
                if name in self.sessions and store.ensure_uid(name) == uid]

    def _journal_plan(self, caller, child, record, given, caller_uid):
        """Keep the answered plan's text in the child's journal, with who answered it and how: one entry
        per JOURNAL_CHUNK characters, since a captured plan may be longer than one entry holds."""
        verdict = 'Plan approved by %s (%s)' % (caller, given['choice']) if given['choice'] != 'feedback' \
            else 'Plan sent back by %s: %s' % (caller, given.get('text', ''))
        chunks = _chunks(verdict + '\n\n' + ((record.get('plan') or {}).get('text') or ''), JOURNAL_CHUNK)
        ops = [{'op': 'add', 'fields': {'type': 'plan', 'text': chunk if len(chunks) == 1 else
                                        '[%d/%d] %s' % (i, len(chunks), chunk)}} for i, chunk in enumerate(chunks, 1)]
        try:
            widgets.patch(child, 'journal', ops, widgets.actor(caller, None, caller_uid))
        except (OSError, ValueError) as exc:  # the answer is delivered; a lost journal entry must not undo that
            print('Could not journal the plan answer for %s: %s' % (child, exc), flush=True)

    async def user_action(self, name, operation, args):
        """Run a user action (`answer` or `input`, see prompt_answer) where NAME's Zellij runs.

        Not in OPERATIONS: agents reach it only through delegated_answer, for a descendant's plan."""
        result = await self._run_user_action(name, operation, args)
        if result.get('result') not in ('delivered', 'busy'):
            print(_refused_line(name, result), flush=True)
        return result

    async def _run_user_action(self, name, operation, args):
        entry = self.sessions[name]
        if entry['target']['type'] == 'local':
            if operation == 'answer':
                return await asyncio.to_thread(prompt_answer.answer, name, args['prompt_id'], args['answer'])
            return await asyncio.to_thread(prompt_answer.input_line, name, args['pane'], args['text'])
        remote = self.remotes.get(name)
        if remote is None or entry['connection'] != 'connected':
            raise TargetOffline('target offline')
        if operation not in remote.features:
            raise HelperTooOld('The helper on this target cannot %s; update the target helper '
                               '(devbox env bootstrap)' % self.USER_ACTION_LABELS.get(operation, operation))
        request = {'operation': operation, 'session': name, **args}
        if 'typing' in remote.features:  # the lease as of now: one this tab just released must not refuse it
            request['typing'] = _typing_mirror(name)
        try:
            return await remote.call(request, timeout=self.USER_ACTION_TIMEOUT)
        except (RuntimeError, OSError, asyncio.TimeoutError) as exc:
            raise TargetOffline('target offline: %s' % exc) from exc

    async def upload(self, name, args):
        """Write a chunk of a file the user uploads (uploads.write_chunk) into session NAME's working directory."""
        return await self._upload_action(name, 'upload', uploads.write_chunk, args)

    async def cancel_upload(self, name, upload_id):
        return await self._upload_action(name, 'upload-cancel', uploads.cancel, {'upload_id': upload_id})

    async def _upload_action(self, name, operation, local, args):
        """LOCAL with ARGS here, or OPERATION on the target NAME runs on. Raises TargetOffline or HelperTooOld."""
        entry = self.sessions[name]
        if entry['target']['type'] == 'local':
            return await asyncio.to_thread(local, name, entry['cwd'], **args)
        remote = self._upload_helper(name, entry)
        try:
            return await remote.call({'operation': operation, 'session': name, 'cwd': entry['cwd'], **args},
                                     timeout=self.USER_ACTION_TIMEOUT)
        except (RuntimeError, OSError, asyncio.TimeoutError) as exc:
            raise TargetOffline('target offline: %s' % exc) from exc

    def _upload_helper(self, name, entry):
        remote = self.remotes.get(name)
        if remote is None or entry['connection'] != 'connected':
            raise TargetOffline('target offline')
        if 'upload' not in remote.features:
            raise HelperTooOld('The helper on this target cannot take uploads; update the target helper '
                               '(devbox env bootstrap)')
        return remote

    def login_remote(self):
        """The environment the dashboard's OpenBao, Vault or GitHub token belongs in, or None when sessions run on the gateway."""
        name = self.default_environment
        target = self.targets.get(name)
        return None if target is None or target['type'] == 'local' else name

    def target_identity(self, environment):
        """The host or cluster ENVIRONMENT names now: its type and the values that select the target."""
        return _identity(self.targets[environment])

    def names_target(self, environment, identity):
        """Whether ENVIRONMENT is still configured and still names the host or cluster in IDENTITY."""
        configured = self.targets.get(environment)
        return configured is not None and _same_target(identity, configured)

    async def bao_token(self, environment, args):
        """Run the `bao-token` operation on ENVIRONMENT's helper (write the token or look it up)."""
        async with self._target_helper(environment) as remote:
            if 'bao-token' not in remote.features:
                raise HelperTooOld('The helper on %s cannot store the OpenBao or Vault token; update the target helper '
                                   '(devbox env bootstrap)' % environment)
            if args.get('namespace') and 'secrets-namespace' not in remote.features:
                raise HelperTooOld('The helper on %s cannot use a secrets namespace; update the target helper '
                                   '(devbox env bootstrap)' % environment)
            return await remote.call({'operation': 'bao-token', **args}, timeout=self.USER_ACTION_TIMEOUT)

    async def provider_key(self, environment, args):
        """Run the `provider-key` operation on ENVIRONMENT's helper (check key references, save a pasted key or move one)."""
        async with self._target_helper(environment) as remote:
            if 'provider-key' not in remote.features:
                raise HelperTooOld('The helper on %s cannot check or save provider keys; update the target helper '
                                   '(devbox env bootstrap)' % environment)
            _require_own_path(remote, environment, _uses_own_path(args))
            return await remote.call({'operation': 'provider-key', **args}, timeout=self.USER_ACTION_TIMEOUT)

    async def gh_token(self, environment, args):
        """Run the `gh-token` operation on ENVIRONMENT's helper (store the GitHub token, look it up or log out)."""
        async with self._target_helper(environment) as remote:
            if 'gh-token' not in remote.features:
                raise HelperTooOld('The helper on %s cannot store the GitHub login; update the target helper '
                                   '(devbox env bootstrap)' % environment)
            return await remote.call({'operation': 'gh-token', **args}, timeout=self.USER_ACTION_TIMEOUT)

    def model_target(self, config, environment, recorded=None):
        """Where the model list of the provider with Settings entry CONFIG is read for ENVIRONMENT: a
        provider_models.Target when its URL is on a remote target's localhost, else None for the gateway. RECORDED
        is a session's own target, whose list is wanted even after the environment has moved to another."""
        target = recorded or self.targets.get(environment)
        if not target or target.get('type') == 'local' or not provider_models.loopback(config):
            return None
        identity = _identity(target)

        async def ask(request, timeout):
            return await self._ask_models(environment, identity, request, timeout)
        return provider_models.Target(environment, identity, ask)

    async def _ask_models(self, environment, identity, request, timeout):
        """Run `provider-models` on a connection of its own: the sessions' snapshots wait for theirs."""
        if not self.names_target(environment, identity):
            raise TargetOffline('%s no longer names the target this session runs on' % environment)
        async with self._target_helper(environment, shared=False) as remote:
            if 'provider-models' not in remote.features:
                raise HelperTooOld('The helper on %s cannot list models; update the target helper '
                                   '(devbox env bootstrap %s)' % (environment, environment))
            _require_own_path(remote, environment, providers.is_own(request.get('key_ref')))
            return await remote.call({'operation': 'provider-models', **request}, timeout=timeout)

    async def list_pi_models(self, environment=None):
        """Pi's configured model list for ENVIRONMENT: locally, or through its helper's own Pi config."""
        name = environment or self.default_environment
        target = self.targets.get(name)
        if not target or target.get('type') == 'local':
            return await asyncio.to_thread(pi_models.list_models)
        async with self._target_helper(name, shared=False) as remote:
            problem = pi_helper_problem(remote, name, 'list Pi models')
            if problem:
                raise HelperTooOld(problem)
            return await remote.call({'operation': 'pi-models'}, timeout=self.USER_ACTION_TIMEOUT)

    async def target_doctor(self, environment):
        """The helper's doctor report from ENVIRONMENT, for Settings > Environments."""
        if self.targets[environment]['type'] == 'local':
            return await asyncio.to_thread(diagnostics.report)
        async with self._target_helper(environment, shared=False) as remote:
            return await remote.call({'operation': 'doctor'}, timeout=self.USER_ACTION_TIMEOUT)

    @contextlib.asynccontextmanager
    async def _target_helper(self, environment, shared=True):
        """A connected helper on ENVIRONMENT's current target: with SHARED, a connected session's when it
        is bound to that same target (one connected to the host the environment had before an edit is
        not), else a short-lived one of our own. Unshared never touches a session's connection, which may
        be busy past its snapshot timeout, and never installs or updates the helper, whatever auto_bootstrap says."""
        configured = self.targets[environment]
        remote = next((self.remotes[n] for n, e in self.sessions.items()
                       if shared and e.get('environment') == environment and e['connection'] == 'connected'
                       and n in self.remotes and _same_target(e['target'], configured)), None)
        own = remote is None
        try:
            if own:
                config = await environments.resolve(configured)
                remote = Remote(config if shared else {**config, 'auto_bootstrap': False})
                await remote.connect()
            yield remote
        except HelperTooOld:
            raise
        except (RuntimeError, OSError, asyncio.TimeoutError) as exc:
            raise TargetOffline('target offline: %s' % exc) from exc
        finally:
            if own and remote:
                with contextlib.suppress(Exception):
                    await remote.close()

    async def test_environment(self, name):
        """Settings > Environments' Test: reach the target, then greet its helper. Installs nothing,
        so a missing or outdated helper is reported with needs_bootstrap instead of fixed."""
        config = self.targets[name]
        if config['type'] == 'local':
            return {'ok': True, 'needs_bootstrap': False, 'steps': [_step('Reach', True, 'Sessions run on the gateway')]}
        try:
            config = await environments.resolve(config)
            version = await _python_version(config)
        except (RuntimeError, OSError, ValueError, asyncio.TimeoutError) as exc:
            return {'ok': False, 'needs_bootstrap': False, 'steps': [_step('Reach', False, str(exc))]}
        if _python_too_old(version):
            return {'ok': False, 'needs_bootstrap': False, 'steps': [_step(
                'Reach', False, 'python3 %s on the target; devbox needs %d.%d or newer' % ((version,) + PYTHON_MINIMUM))]}
        helper, needs_bootstrap = await _helper_step(config)
        return {'ok': helper['ok'], 'needs_bootstrap': needs_bootstrap,
                'steps': [_step('Reach', True, 'python3 %s' % version), helper]}

    def reload_targets(self):
        """Re-read the environments after the Settings page changed one. New sessions and
        reconnects use the new configuration; connected sessions keep their connection."""
        self.targets = environments.load()

    def links(self, name):
        """NAME's observability links: its environment's current templates, filled from the target the session
        connected to. None once the environment is retargeted, since its URLs may describe another cluster."""
        entry = self.sessions[name]
        configured = self.targets.get(entry['environment']) or {}
        if not configured.get('links') or not _same_target(entry['target'], configured):
            return []
        return environments.session_links(configured['links'],
                                          {**entry['target'], 'environment': entry['environment'], 'session': name})

    def sessions_in(self, environment):
        return sorted(n for n, e in self.sessions.items() if e.get('environment') == environment)

    def _nudge_local(self):
        """Nudge idle local agents about urgent unread messages (the remote
        helper does the same for its sessions inside each snapshot)."""
        for name, entry in list(self.sessions.items()):
            if entry['target']['type'] == 'local':
                messages.nudge_due(name, functools.partial(self.status, name), still_needed=self._digest_prompts_pending)

    def _digest_prompts_pending(self, watch):
        """Whether the WATCH prompts ({child, type, prompt_id}) of an urgent digest still need the PM:
        "needed" while one is pending (or its child's state is unknown) and nobody types in the child,
        "typing" while one is pending but the user is typing there, else "gone". A prompt with an id
        is matched by it, so a replacement prompt of the same type is a different prompt."""
        nodes, verdict = self.hub.nodes, 'gone'
        for w in watch:
            node = nodes.get(w['child'])
            unknown = node is None or node.get('state') == 'unavailable'  # no news is not an answer
            if unknown or any(_same_prompt(w, p) for p in node.get('prompts', ())):
                if not store.typing_held(w['child']):
                    return 'needed'
                verdict = 'typing'
        return verdict

    async def send_digests(self):
        """One digest message to each parent whose children's events are due (messages.digest_due)."""
        nodes = dict(self.hub.nodes)
        for name, node in nodes.items():
            if name not in self.sessions or not (node['children'] or messages.has_digest(name)):
                continue  # a former PM keeps its digest, so its last child's ending is reported
            waiting = {c: [p.get('type') for p in nodes[c]['prompts']] for c in node['children']
                       if c in nodes and nodes[c]['prompts']}
            try:
                unknown = {c for c in node['children'] if c in nodes and nodes[c].get('state') == 'unavailable'}
                digest = await asyncio.to_thread(messages.digest_due, name, waiting, None, self.started_at, unknown,
                                                 _pm_cache(node))
                if digest and name in self.sessions:  # a kill may land during the thread; delivering remakes the folder
                    body, urgent, watch, fields = digest
                    await message_router._route(self, messages.DIGEST_SENDER, name, None, 'update', body,
                                                'urgent' if urgent else 'quiet', watch, **fields)
            except (OSError, ValueError) as exc:
                print('Could not send the digest to %s: %s' % (name, exc), flush=True)

    async def poll(self):
        """Once a second: every remote relay, the status hub, nudges, the notifier, the PR watcher and updates.

        Nothing here may stop the loop. Relayed requests run as tasks of their own
        (_relay), so a slow or hung operation delays only its own answer, and a
        session ended meanwhile (a relayed kill) is skipped, not looked up.
        """
        ticks = 0
        while True:
            ticks += 1
            await asyncio.gather(*(self._poll_remote(name, remote) for name, remote in list(self.remotes.items())))
            # After the remote snapshots, so a remote change reaches the hub in the same second.
            await self.hub.tick()
            if ticks % STATS_FLUSH_TICKS == 0:
                self._flush_stats_later()
            if ticks % 5 == 0:
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(self._nudge_local)
                with contextlib.suppress(Exception):
                    await self.send_digests()
            if ticks % 2 == 0:  # attention events reach the event stream with ntfy unset too
                with contextlib.suppress(Exception):
                    await self.notifier.cycle(self)
                with contextlib.suppress(Exception):
                    await self.auto_actions.cycle(self)
            if ticks % watches.CYCLE_TICKS == 0 and self._watch_idle():
                self._watch_task = asyncio.ensure_future(self._watch_cycle())
            if ticks % spend_watch.CYCLE_TICKS == 0 and (self._spend_task is None or self._spend_task.done()):
                self._spend_task = asyncio.ensure_future(self._spend_cycle())
            if ticks % pr_watcher.WAIT_TICKS == 0:
                with contextlib.suppress(Exception):
                    self.pr_events.sync(pr_watcher.push_refs())
                if self._ci_wait_due():
                    self._ci_wait_task = asyncio.ensure_future(self._ci_wait_cycle())
            elif self.pr_events.due() and self._ci_wait_idle():
                self._ci_wait_task = asyncio.ensure_future(self._ci_wait_cycle(polling=False))
            if ticks % pr_watcher.CYCLE_TICKS == 0:
                with contextlib.suppress(Exception):
                    await pr_watcher.cycle(self)
                if self._release_task is None or self._release_task.done():
                    self._release_task = asyncio.ensure_future(self._release_cycle())
            if ticks % updates.CYCLE_TICKS == 0:
                with contextlib.suppress(Exception):
                    await updates.cycle(self)
            if ticks % dotfiles.CYCLE_TICKS == 0 and self.dotfiles.check_due():
                self._dotfiles_task = asyncio.ensure_future(self._dotfiles_check())
            await asyncio.sleep(1)

    async def _dotfiles_check(self):
        """One fetch of the dotfiles checkout, off the poll loop so a slow remote never holds up the sessions."""
        try:
            await self.dotfiles.check()
        except Exception as exc:  # the next check tries again
            print('dotfiles: the check failed: %s' % (exc or type(exc).__name__), flush=True)

    async def _release_cycle(self):
        """One pass of release discovery, off the poll loop so slow GitHub reads never hold up the sessions."""
        with contextlib.suppress(Exception):
            await pr_watcher.release_cycle(self)

    def _watch_idle(self):
        return self._watch_task is None or self._watch_task.done()

    async def _watch_cycle(self):
        """One pass over the child watches, off the poll loop so a slow delivery to a remote watcher never holds
        up the sessions."""
        with contextlib.suppress(Exception):
            await asyncio.wait_for(watches.cycle(self), watches.BUDGET)

    async def _spend_cycle(self):
        """One pass over the providers' spending limits, off the poll loop so a slow provider never holds up the sessions."""
        try:
            await asyncio.wait_for(spend_watch.cycle(self), spend_watch.BUDGET)
        except Exception as exc:  # the next pass tries again
            print('Spending limits: %s' % (exc or type(exc).__name__), flush=True)

    def note_child_message(self, sender, recipient, kind, body):
        """The message router's report of a message SENDER sent: it may end a watch of SENDER (watches)."""
        try:
            watches.note_message(self, sender, recipient, kind, body)
        except (OSError, ValueError) as exc:
            print('Could not check the watches of %s: %s' % (sender, exc), flush=True)

    def _ci_wait_idle(self):
        return self._ci_wait_task is None or self._ci_wait_task.done()

    def _ci_wait_due(self):
        """A fast CI-wait poll is due while a wait is pending and the last poll has finished."""
        return self._ci_wait_idle() and ci_waits.pending()

    async def _ci_wait_cycle(self, polling=True):
        """One CI-wait pass, off the poll loop so its fetches and log tails never hold up the sessions: a poll
        (POLLING), or only the PRs push said have news. A pass cut off by its budget leaves those PRs due."""
        due = self.pr_events.take_due()
        try:
            await asyncio.wait_for(pr_watcher.wait_cycle(self, due=due, polling=polling), pr_watcher.WAIT_BUDGET)
        except Exception:
            self.pr_events.requeue(due)

    async def _poll_remote(self, name, remote):
        """Exchange one snapshot with a remote session and start its new requests."""
        entry = self.sessions.get(name)
        if not entry or self.remotes.get(name) is not remote or entry['connection'] != 'connected':
            return
        try:
            await message_router.flush_outbox(self, name)
            await self.sync_meta(name)
            self.start_hook_sync(name, remote)
            request = {'operation': 'snapshot', 'sessions': [name],
                       'responses': self.responses.pop(name, {})}
            if 'typing' in remote.features:
                request['typing'] = _typing_mirror(name)
            result = await remote.call(request)
            self.remote_states[name] = result['states'][name]
            self.remote_fetched[name] = time.monotonic()
            self._queue_spooled(name, self.remote_states[name].pop('telemetry', None))
            self._queue_spooled(name, result.get('telemetry'))  # the helper's own failures
            for request in result['requests']:
                ident = request.get('id')
                # A request stays queued until its answer is delivered, so it reappears while it runs.
                if request.get('session') != name or ident in self._relay_tasks or ident in self.responses.get(name, {}):
                    continue
                self._relay_tasks[ident] = asyncio.create_task(self._relay(name, request))
        except Exception as exc:
            if self.remotes.get(name) is not remote or name not in self.sessions or name in self.killing:
                return  # ended, ending or replaced while this snapshot was in flight
            print('Relay for %s failed: %s' % (name, exc), flush=True)
            self.remote_states[name] = {'state': 'unavailable', 'agents': []}
            await self.disconnect(name)  # also reaps the dead terminal, so ensure() can reattach
            self.reattach(name)

    def _queue_spooled(self, name, records):
        """Keep the counters a helper returned for the status hub, which counts them with the session's role
        and model off the event loop. At most stats.MAX_SPOOLED wait per session; the rest count as dropped."""
        if not isinstance(records, list) or not records:
            return
        queued = self.spooled_telemetry.setdefault(name, [])
        room = max(stats.MAX_SPOOLED - len(queued), 0)
        queued.extend(records[:room])
        if len(records) > room:
            stats.count('telemetry.dropped', len(records) - room, reason='cap')

    async def _relay(self, name, request):
        """Run one relayed request; its answer goes out with the session's next snapshot."""
        try:
            answer = await asyncio.wait_for(self.operation(name, request['operation'], request['args']), self.RELAY_TIMEOUT)
        except asyncio.TimeoutError:
            answer = {'error': '%s did not finish within %ds' % (request['operation'], self.RELAY_TIMEOUT)}
        except Exception as exc:
            answer = {'error': str(exc)}
        finally:
            self._relay_tasks.pop(request['id'], None)
        if name in self.sessions:
            self.responses.setdefault(name, {})[request['id']] = answer

    async def listening(self, name):
        """The ports NAME's processes listen on (listen_ports entries), or None when they can't be read."""
        if self.sessions[name]['target']['type'] != 'local':
            return listen_ports.clean(self.remote_states.get(name, {}).get('ports'))
        cached = self.hub.status(name) if self.hub.fresh else None
        if cached is not None:
            return cached.get('ports')
        found = await asyncio.to_thread(listen_ports.scan)
        return None if found is None else found.get(name, [])

    async def loopback_port(self, name, port):
        """A port on devbox's own loopback that reaches `port` in the session's environment."""
        if self.sessions[name]['target']['type'] == 'local':
            return port
        return (await self.forward(name, port))['port']

    async def forward(self, name, port):
        port = int(port)
        if not 1 <= port <= 65535:
            raise ValueError('Port must be between 1 and 65535')
        entry = self.sessions[name]
        if entry['connection'] != 'connected':
            raise ValueError('Session is disconnected')
        if entry['target']['type'] == 'local':
            return {'url': f'http://127.0.0.1:{port}', 'port': port, 'target': 'remote'}
        ident = f'{name}:{port}'
        if ident not in self.forwards:
            tasks = set()
            async def connect(reader, writer):
                task = asyncio.current_task()
                tasks.add(task)
                proc = None
                try:
                    proc = await asyncio.create_subprocess_exec(*environments.transport(entry['target'],
                        environments.helper_command(entry['target'], 'forward', str(port))), stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
                    async def pipe(source, dest):
                        while chunk := await source.read(65536):
                            dest.write(chunk)
                            await dest.drain()
                        if dest.can_write_eof():
                            dest.write_eof()
                    await asyncio.wait_for(asyncio.gather(pipe(reader, proc.stdin), pipe(proc.stdout, writer)), 300)
                except (OSError, asyncio.TimeoutError, ConnectionError):
                    pass
                finally:
                    tasks.discard(task)
                    writer.close()
                    if proc and proc.returncode is None:
                        proc.terminate()
                        await proc.wait()
            server = await asyncio.start_server(connect, '127.0.0.1', 0)
            self.forwards[ident] = {'session': name, 'server': server, 'tasks': tasks, 'port': server.sockets[0].getsockname()[1]}
        return {'url': f'http://127.0.0.1:{self.forwards[ident]["port"]}',
                'port': self.forwards[ident]['port'], 'target': 'remote'}

    async def close(self):
        await self.browser.stop()
        await self.pr_events.close()
        await self.dotfiles.close()
        for task in self._relay_tasks.values():
            task.cancel()
        await asyncio.gather(*self._relay_tasks.values(), return_exceptions=True)
        for task in self._restore_tasks.values():
            task.cancel()
        await asyncio.gather(*self._restore_tasks.values(), return_exceptions=True)
        for entry in self.sessions.values():
            entry['restore'] = entry['connection'] == 'connected' or bool(entry.get('restore_pending'))
        for name in list(self.children):
            await self.disconnect(name)
        with contextlib.suppress(Exception):  # best effort, after the cleanup that matters
            await asyncio.wait_for(asyncio.to_thread(self.hub.meter.flush), 5)


def _attention_options(args, now):
    """The snooze end or workflow an attention action carries. A snooze takes `for` (1h, 30m, tomorrow or an
    epoch) or `next_event`; a workflow of '' or `auto` goes back to inferring it."""
    action = args.get('action')
    if action == 'snooze':
        if args.get('next_event'):
            return {'next_event': True}
        if not args.get('for'):
            raise ValueError('snooze needs for (1h, 30m, tomorrow or an epoch) or next_event')
        return {'until': attention.snooze_until(args['for'], now)}
    if action == 'workflow':
        flow = args.get('workflow') or None
        return {'flow': None if flow == 'auto' else flow}
    return {}


def _widget_change_text(target, widget, change, by):
    """The adder's notice: which item, what happened to it, and who did it."""
    item = change['before']
    who = 'the user' if by['session'] == widgets.USER else by['session'] + (':' + by['pane'] if by.get('pane') else '')
    if change['op'] == 'remove':
        what = 'removed'
    else:
        stamps = ('v', 'updated_by', 'updated_at', widgets.spec(widget).closed_at)
        what = 'changed (%s)' % ', '.join('%s: %s' % (k, change['after'].get(k)) for k in _changed_fields(item, change['after'], stamps))
    return '%s %s on %s: "%s" was %s by %s' % (widget, item['id'], target, item.get('text', ''), what, who)


def _changed_fields(before, after, stamps):
    return [k for k in after if k not in stamps and after[k] != before.get(k)]
