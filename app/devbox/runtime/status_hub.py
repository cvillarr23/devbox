"""Every session's status, computed once per second and shared by every reader.

The poll loop calls `StatusHub.tick`. One tick walks /proc once (on a worker thread), reads
each local session's agent records (with their pending prompts), unread count and branch,
and merges the remote snapshots the poll loop already holds. `Runtime.status`, the notifier, the nudger and
the PM tree all read the result, so their cost no longer grows with open tabs or children.

A PM's subtree is served as a snapshot (`tree`) and as a stream of patches to subscribers:
a patch carries only the whole nodes that changed since that subscriber's last event. A subscriber
with no root (`subscribe_all`, the gateway-wide stream) gets every session, plus `link` and
`attention` events.
"""
import asyncio
import json
import os
import time
from pathlib import Path

from devbox.agents import agent_process
from devbox.agents import listen_ports
from devbox.ci import ci_waits
from devbox.agents import agent_state
from devbox.store import devbox_store as store
from devbox.store import counter_spool
from devbox.store import events
from devbox.store import providers
from devbox.store import settings_registry
from devbox.store import stats
from devbox.store import telemetry_catalog as catalog
from devbox.messaging import message_router
from devbox.messaging import messages
from devbox import usage
from devbox.runtime import attention
from devbox.runtime import provider_models
from devbox.runtime import stalls
from devbox.runtime import stuck
from devbox.widgets import widgets
from devbox.store import work_items

DEPTH = 2           # default subtree depth below the root
STALE = 5           # seconds after the last good tick when readers stop trusting the cache
LOG_EVERY = 60      # seconds between two logged tick failures
WARM_EVERY = 60     # seconds before the hub asks again for a model list it could not read; doubles per failure
WARM_MAX = 900      # the longest wait between two such asks
WARM_AT_ONCE = 2    # background model-list asks running at a time
WARM_TIMEOUT = 15   # seconds one background ask may take in all
MAX_STREAMS = 64    # open event streams, all PM pages and gateway-wide streams together
UNAVAILABLE = {'state': 'unavailable', 'agents': []}


def public_status(status):
    """The /status shape: the branch and ports are for the tree only."""
    return {k: v for k, v in status.items() if k not in ('branch', 'typing', 'ports')}


class Subscriber:
    """One open stream. `changes` coalesces node updates until the stream writes them.
    A ROOT of None means every session, flat."""

    def __init__(self, root, depth):
        self.root, self.depth = root, depth
        self.sent = {}      # name -> the node JSON this subscriber last received
        self.changes = {}   # name -> node, or None for a node that left the subtree
        self.events = []    # (kind, data) to write before the next patch
        self.rev = 0
        self.closed = False  # the server is stopping: end the stream
        self.wake = asyncio.Event()

    def take(self):
        """(rev, changed nodes, events) not yet written, clearing them."""
        changes, events = self.changes, self.events
        self.changes, self.events = {}, []
        self.wake.clear()
        return self.rev, changes, events


class StatusHub:
    def __init__(self, runtime):
        self.runtime = runtime
        self.statuses = {}   # name -> status, with branch
        self.metas = {}      # name -> meta.json, as of the last tick
        self.counts = {}     # name -> widget counters (widgets.counters), as of the last tick
        self.nodes = {}      # name -> tree node without depth
        self._texts = {}     # name -> JSON of nodes[name], to detect changes
        self.rev = 0
        self.subscribers = set()
        self._pr = (None, {})  # (pr-status.json mtime, its contents)
        self.ticked_at = None  # monotonic time of the last good tick
        self._logged_at = None
        self._high = None  # names whose context was past context_high at the last tick; None before the first
        self._tracker = stuck.Tracker()
        self._stuck = None  # names flagged stuck at the last tick; None before the first
        self._stalls = stalls.Tracker()
        self._started = None  # (name, uid) of the sessions whose agent had run a hook at the last tick; None before the first
        self._prompts = None  # name -> {prompt id: record}, as of the last tick; None before the first
        self._signals = None  # name -> {pane: hook signals}, as of the last tick; None before the first
        self._first_seen = {}  # (name, cause key) -> when a cause with no stamp of its own was first seen
        self._todo_revs = {}  # name -> (todo widget rev, when it last changed); progress for stall detection
        self._attention_writes = {}  # name -> [change], applied to attention.json on the next tick's worker thread
        self._cold_providers = {}  # list key (provider id, target key) not cached at the last tick -> (id, target)
        self._warm_after = {}  # list key -> (monotonic time before which it isn't asked again, its wait)
        self._warming = {}  # list key -> its background ask still running
        self.meter = stats.TickMeter()  # tick durations and failures, for GET /api/stats
        self._observed = {}  # name -> the stats observation its sidecar last recorded

    @property
    def fresh(self):
        """Whether the last good tick is recent; when not, readers compute status themselves."""
        return self.ticked_at is not None and time.monotonic() - self.ticked_at < STALE

    def status(self, name):
        """NAME's status from the last tick, or None before its first one."""
        return self.statuses.get(name)

    def forget(self, name):
        """Drop NAME's cached status, so the next read computes it (after an ack)."""
        self.statuses.pop(name, None)

    async def tick(self):
        """One tick, timed into the meter; a failure is logged (at most once a minute) and leaves the cache to go stale."""
        started = time.monotonic()
        try:
            await self._tick()
        except Exception as exc:
            now = time.monotonic()
            self.meter.observe(now - started, failed=True)
            stats.count_exception('hub', exc)
            if self._logged_at is None or now - self._logged_at >= LOG_EVERY:
                self._logged_at = now
                print('status hub: tick failed: %s: %s' % (type(exc).__name__, exc), flush=True)
            return
        self.ticked_at = time.monotonic()
        self.meter.observe(self.ticked_at - started)

    async def _tick(self):
        rt = self.runtime
        entries = {n: {'local': e['target']['type'] == 'local', 'env_type': e['target']['type'], 'cwd': e.get('cwd', ''),
                       'environment': e.get('environment', ''), 'connection': e.get('connection', ''),
                       'provider': e.get('provider'), 'target': e['target']}
                   for n, e in rt.sessions.items()}
        remote_states = dict(rt.remote_states)
        self._observe_snapshot_ages(entries, dict(rt.remote_fetched))
        writes, self._attention_writes = self._attention_writes, {}
        spooled, rt.spooled_telemetry = rt.spooled_telemetry, {}
        statuses, metas, prs, counts, waits, judging = await asyncio.to_thread(self._compute, entries, remote_states, writes, spooled)
        self._update(entries, statuses, metas, prs, counts, waits, judging)
        self._give_folders(statuses)
        self._warm_models()

    def _give_folders(self, statuses):
        """Make the folder of each live session that has an agent but has written nothing yet (a Codex without hooks,
        a remote session behind an older helper), so the next tick can keep its records. Done here on the event
        loop, where no kill can come between the check and the write."""
        for name, status in statuses.items():
            if not status.get('agents') or name not in self.runtime.sessions or os.path.isdir(store.session_dir(name)):
                continue
            try:
                store.ensure_uid(name, create=True)
            except (OSError, ValueError) as exc:
                print('status hub: %s: could not make its folder: %s' % (name, exc), flush=True)

    def _warm_models(self):
        """Fetch the model list of each provider a session runs on and the cache lacks, in the background, so the
        usage chip has the model's window and prices without anyone opening a form. A few asks run at a time, each
        within WARM_TIMEOUT, and a provider whose list can't be read waits longer after each failure."""
        now = time.monotonic()
        for key, (ident, target) in sorted(self._cold_providers.items(), key=str):
            if len(self._warming) >= WARM_AT_ONCE:
                return
            if key not in self._warming and now >= self._warm_after.get(key, (0, 0))[0]:
                self._warming[key] = asyncio.ensure_future(self._warm(key, ident, target))

    async def _warm(self, key, ident, target):
        try:
            ok = await _warmed(ident, self.runtime.login_remote(), target)
        finally:
            self._warming.pop(key, None)
        self._warm_after[key] = (0, 0) if ok else _backed_off(self._warm_after.get(key), time.monotonic())

    def _model_target(self, entry, config):
        """Where the list of the session with gateway ENTRY, on the provider with Settings entry CONFIG, is read."""
        if entry['local'] or not config:
            return None
        return self.runtime.model_target(config, entry['environment'], entry['target'])

    @staticmethod
    def _observe_snapshot_ages(entries, fetched):
        """Age of each remote session's last helper snapshot, by env type."""
        now = time.monotonic()
        for name, entry in entries.items():
            if not entry['local'] and name in fetched:
                env_type = entry['env_type'] if entry['env_type'] in catalog.ENV_TYPES else 'other'
                stats.observe_value('perf.remote_snapshot_age_seconds', now - fetched[name], env_type=env_type)

    def _compute(self, entries, remote_states, writes=None, spooled=None):
        """Worker thread: one /proc walk for every local session, then file reads only, besides the attention
        record changes the last tick queued. Widget counters and attention records are read for remote
        sessions too: both live on the gateway. A kill can archive a session's folder at any point of this, so
        nothing here may create one: take the session lock with `create=False`."""
        _write_attention(writes or {})
        local = [n for n, e in entries.items() if e['local']]
        levels = (settings_registry.get('sessions.context_warn_tokens'), settings_registry.get('sessions.context_high_tokens'),
                  usage.parse_context_window(settings_registry.get('sessions.context_window')))
        discovered = agent_process.processes() if local else []
        listening = listen_ports.scan() if local else None
        registry = providers.load() if any(e.get('provider') for e in entries.values()) else {}
        cold = {}
        statuses, metas, counts = {}, {}, {}
        spooled = dict(spooled or {})  # name -> telemetry counters its session's code spooled
        for name, entry in entries.items():
            try:
                if entry['local']:
                    status = agent_state.session_status(name, discovered, create=False)
                    status = {**status, 'unread': messages.unread_count(name),
                              'branch': store.session_branch(status, entry['cwd']),
                              'ports': _session_ports(listening, name)}
                    spooled[name] = spooled.get(name, []) + counter_spool.take(name)
                    summary = usage.for_status(status, *levels, hints=_launch_models(name))
                    if summary:
                        status['usage'] = summary
                else:
                    # A helper without the prompts and branch features sends neither: show none.
                    status = {'branch': '', **remote_states.get(name, UNAVAILABLE)}
                    status['unread'] = status.get('unread', 0) + message_router.queued_count(name)
                    status = _relevelled(name, status, levels)
                provider = _session_provider(entry.get('provider'), registry)
                if provider:
                    config = registry.get(provider['id'])
                    target = self._model_target(entry, config)
                    status = _with_provider(status, provider, config, target)
                    if _list_wanted(entry, config, provider, target):
                        cold[provider['id'], target.key if target else None] = (provider['id'], target)
                status = _with_model(name, status, provider)
                status['typing'] = store.typing_holders(name)  # the lease lives in the gateway's store
                metas[name] = store.read_meta(name)
                counts[name] = widgets.counters(name)
            except Exception as exc:  # one broken session must not stop the others
                print('status hub: %s: %s' % (name, exc), flush=True)
                stats.count_exception('hub', exc)
                if name in self.statuses:
                    statuses[name], metas[name] = self.statuses[name], self.metas.get(name, {})
                    counts[name] = self.counts.get(name)
                continue
            statuses[name] = status
        self._flag_stuck(statuses, [n for n in local if n in statuses])
        self._log_prompts(statuses, metas)
        self._log_stuck(statuses, metas)
        self._log_started(statuses, metas)
        prs = self._read_prs()
        now = time.time()
        self._log_stalls(statuses, metas, prs, ci_waits.holding(now))
        self._log_context(statuses, metas)
        self._log_signals(statuses)
        self._record_stats(entries, statuses)
        _count_spooled(spooled, statuses, metas)
        self._cold_providers = cold
        judging = {'records': {n: store.read_attention(n) for n in statuses}, 'settings': _attention_settings()}
        return statuses, metas, prs, counts, _wait_nodes(now), judging

    def _log_prompts(self, statuses, metas):
        """A `prompt` event in the parent's log for each prompt that opened or ended since the last tick,
        for the PM digest. The first tick only seeds; how a prompt ended is worked out by the digest,
        since the answer's audit record may be written after the prompt is gone."""
        before = self._prompts
        now = {name: {p['id']: p for p in _prompts(status) if isinstance(p.get('id'), str)}
               for name, status in statuses.items()}
        for name, status in statuses.items():
            if status.get('state') == 'unavailable' and before:  # a remote child out of reach: nothing ended
                now[name] = before.get(name, {})
        self._prompts = now
        if before is None:
            return
        for name, current in now.items():
            old = before.get(name, {})
            changes = [('opened', current[i]) for i in current if i not in old]
            changes += [('ended', old[i]) for i in old if i not in current]
            meta = metas.get(name, {})
            parent = store.parent_session(meta)
            if not changes or not parent or parent not in statuses or not store.link_valid(meta):
                continue  # a gone parent's name, reused by a new session, hears nothing
            for action, prompt in changes:
                try:
                    events.append(parent, 'prompt', create=False, child=name, action=action, prompt_id=prompt['id'],
                                  prompt_type=prompt.get('type'), labels=_labels(prompt))
                except (OSError, ValueError) as exc:
                    print('status hub: %s: could not log a prompt event: %s' % (name, exc), flush=True)

    def _flag_stuck(self, statuses, local):
        """Set `stuck` on each local status (and its blocked agent) whose agent or one of its commands has sat in
        an uninterruptible wait long enough. The state stays `working`: this is a flag, not a state."""
        found = self._tracker.update({n: statuses[n].get('agents', []) for n in local}, time.time())
        for name in local:
            if name in found:
                statuses[name] = {**statuses[name], 'stuck': found[name]}

    def _log_stuck(self, statuses, metas):
        """A `stuck` event (`opened` or `cleared`) in the parent's log for each child that became stuck or
        recovered since the last tick, for the PM digest. The first tick only seeds."""
        before = self._stuck
        self._stuck = {n: s['stuck'] for n, s in statuses.items() if s.get('stuck')}
        if before is None:
            return
        changes = [('opened', n, self._stuck[n]) for n in self._stuck if n not in before]
        changes += [('cleared', n, before[n]) for n in before if n not in self._stuck and n in statuses]
        for action, name, record in changes:
            meta = metas.get(name, {})
            parent = store.parent_session(meta)
            if not parent or parent not in statuses or not store.link_valid(meta):
                continue
            try:
                events.append(parent, 'stuck', create=False, child=name, action=action, pid=record.get('pid'), state=record.get('state'),
                              command=record.get('command'), since=record.get('since'))
            except (OSError, ValueError) as exc:
                print('status hub: %s: could not log a stuck event: %s' % (name, exc), flush=True)

    def _log_started(self, statuses, metas):
        """A `child_started` event in the parent's log for each child whose agent ran its first hook since the last
        tick, for the PM digest. Keyed by uid, so a reused name starts again. The first tick only seeds, and a
        child out of reach keeps what it had."""
        before = self._started
        now = {(n, metas.get(n, {}).get('uid')) for n, s in statuses.items() if stalls.last_hook(s) is not None}
        if before is not None:
            now |= {key for key in before if (statuses.get(key[0]) or {}).get('state') == 'unavailable'}
        self._started = now
        if before is None:
            return
        for name, uid in _new_starts(before, now):
            meta = metas.get(name, {})
            parent = store.parent_session(meta)
            if not parent or parent not in statuses or not store.link_valid(meta):
                continue
            try:
                events.append(parent, 'child_started', create=False, child=name, child_uid=uid)
            except (OSError, ValueError) as exc:
                print('status hub: %s: could not log a started event: %s' % (name, exc), flush=True)

    def _log_stalls(self, statuses, metas, prs, holding=()):
        """A `stalled` event (`opened` or `cleared`) and a `ci_gave_up` event in the parent's log for each child that
        stalled, recovered or gave up on red CI since the last tick (stalls.Tracker), for the PM digest. The first
        tick only seeds, and a child out of reach is left alone."""
        parents = {n: store.parent_session(metas.get(n, {})) for n in statuses}
        children = {n: _stall_input(n, statuses[n], prs.get(n), parent, n in holding) for n, parent in parents.items()
                    if parent in statuses and store.link_valid(metas.get(n, {})) and statuses[n].get('state') != 'unavailable'}
        for kind, name, fields in self._stalls.update(children, time.time()):
            try:
                events.append(parents[name], kind, create=False, child=name, **fields)
            except (OSError, ValueError) as exc:
                print('status hub: %s: could not log a %s event: %s' % (name, kind, exc), flush=True)

    def _log_signals(self, statuses):
        """Records in each session's own log for what its hook signals gained since the last tick:
        subagents that started or stopped, compactions, checkpoints, summaries and stop failures.
        The first tick only seeds, and a remote session out of reach keeps what it had."""
        before = self._signals
        now = {name: _pane_signals(status) for name, status in statuses.items()}
        for name, status in statuses.items():
            if status.get('state') == 'unavailable' and before:
                now[name] = before.get(name, {})
        self._signals = now
        if before is None:
            return
        for name, panes in now.items():
            for pane, signals in panes.items():
                for kind, fields in _signal_records(before.get(name, {}).get(pane, {}), signals):
                    try:
                        events.append(name, kind, create=False, pane=pane, **fields)
                    except (OSError, ValueError) as exc:
                        print('status hub: %s: could not log a %s event: %s' % (name, kind, exc), flush=True)

    def _record_stats(self, entries, statuses):
        """Each session's sidecar for GET /api/stats, written only when what it counts changed. A remote
        session out of reach is left alone, and a failed write never fails the tick."""
        self._observed = {n: seen for n, seen in self._observed.items() if n in statuses}
        for name, status in statuses.items():
            seen = stats.observation(status) if status.get('state') != 'unavailable' else None
            if seen is None or seen == self._observed.get(name):
                continue
            try:
                stats.record(name, seen, entries.get(name, {}).get('env_type'))
                self._observed[name] = seen
            except (OSError, ValueError) as exc:
                print('status hub: %s: could not record stats: %s' % (name, exc), flush=True)

    def _log_context(self, statuses, metas):
        """A `context_high` event in the parent's log for each child whose context crossed context_high since
        the last tick, for the PM digest. The first tick only seeds, and a child that drops below the level is
        reported again when it crosses it again. A remote child out of reach keeps what it had."""
        before = self._high
        self._high = {n for n, s in statuses.items() if _context_high(s, n in (before or ()))}
        if before is None:
            return
        parents = _parents(metas)
        for name in (self._high - before) & parents:
            meta = metas.get(name, {})
            parent = store.parent_session(meta)
            if not parent or parent not in statuses or not store.link_valid(meta):
                continue
            try:
                events.append(parent, 'context_high', create=False, child=name, pct=statuses[name]['usage'].get('pct'))
            except (OSError, ValueError) as exc:
                print('status hub: %s: could not log a context event: %s' % (name, exc), flush=True)

    def branch(self, name):
        """The branch of session NAME from the last poll ('' when unknown)."""
        return (self.statuses.get(name) or {}).get('branch') or ''

    def ci_wait(self, name):
        """Session NAME's pending CI wait as of the last tick, or None."""
        return (self.nodes.get(name) or {}).get('ci_wait')

    def attention(self, name):
        """Session NAME's attention block as of the last tick, or None before its first one."""
        return (self.nodes.get(name) or {}).get('attention')

    def rollup(self, name):
        """PM NAME's roll-up over its descendants as of the last tick; None for a session with no children."""
        return (self.nodes.get(name) or {}).get('rollup')

    def pr_list(self, name):
        """Every PR of session NAME with its live state, as the PR watcher last wrote it."""
        return _prs(self._read_prs().get(name))

    def _read_prs(self):
        """<state>/pr-status.json (session -> PR summary), read again only when it changes."""
        path = Path(store.state_dir()) / 'pr-status.json'
        try:
            mtime = path.stat().st_mtime_ns
        except OSError:
            self._pr = (None, {})
            return {}
        if mtime != self._pr[0]:
            try:
                data = json.loads(path.read_text())
            except (OSError, ValueError):
                data = {}
            self._pr = (mtime, data if isinstance(data, dict) else {})
        return self._pr[1]

    def _update(self, entries, statuses, metas, prs, counts, waits=None, judging=None):
        children = {}
        for name, meta in metas.items():
            parent = store.parent_session(meta)
            if parent and store.link_valid(meta):
                children.setdefault(parent, []).append(name)
        browser = getattr(self.runtime, 'browser', None)
        last_opens = browser.last_open if browser else {}
        pending = {}
        for request in list(browser.requests.values() if browser else ()):  # links an agent asked this viewer to open
            if request['status'] not in ('opened', 'dismissed'):
                pending.setdefault(request['session'], []).append(request['id'])
        nodes = {}
        for name, status in statuses.items():
            meta = metas.get(name, {})
            parent = store.parent_session(meta)
            nodes[name] = _node(name, entries[name], status, meta, parent,
                                parent and meta.get('kind') != 'shell' and (parent not in entries or not store.link_valid(meta)),
                                sorted(children.get(name, [])), prs.get(name),
                                last_opens.get(name, 0), sorted(pending.get(name, ())), counts.get(name),
                                (waits or {}).get(name))
        self._judge(nodes, judging or {'records': {}, 'settings': _attention_settings()})
        texts = {n: json.dumps(node, sort_keys=True) for n, node in nodes.items()}
        self.statuses, self.metas, self.counts = statuses, metas, counts
        if texts != self._texts:
            self.rev += 1
            self.nodes, self._texts = nodes, texts
            for subscriber in list(self.subscribers):
                self._diff(subscriber)

    def _judge(self, nodes, judging):
        """Add `attention` to every node and `rollup` to every PM, and queue the attention record changes the
        nodes call for: resolved causes pruned, workflow milestones marked."""
        now = time.time()
        seen_keys = set()
        for name, node in nodes.items():
            record = judging['records'].get(name) or dict(store.ATTENTION_DEFAULTS)
            self._todo_change(name, node, now)
            ctx = self.attention_context(name, node, record, now, judging['settings'], remember=True)
            below = attention.descendants(name, nodes) if node['children'] else []
            node['attention'], active = attention.block(node, ctx, below)
            seen_keys |= {(name, key) for key in active}
            self._queue_attention_writes(name, node, record, active, now)
        for name, node in nodes.items():
            node['rollup'] = attention.rollup(attention.descendants(name, nodes)) if node['children'] else None
        self._first_seen = {k: v for k, v in self._first_seen.items() if k in seen_keys}
        self._todo_revs = {n: v for n, v in self._todo_revs.items() if n in nodes}

    def attention_context(self, name, node, record, now, settings=None, remember=False):
        """What judging NAME's NODE needs beyond the node: the settings, its RECORD, its last progress and when
        each cause without a stamp of its own was first seen (recorded only with REMEMBER, on a tick)."""
        stall, levels = settings or _attention_settings()
        if remember:
            first_seen = lambda key: self._first_seen.setdefault((name, key), now)  # noqa: E731
        else:
            first_seen = lambda key: self._first_seen.get((name, key), now)  # noqa: E731
        todo_at = (self._todo_revs.get(name) or (None, None))[1]
        return attention.Context(now, stall, levels, record, attention.progress_at(node, todo_at), first_seen)

    def _todo_change(self, name, node, now):
        """When NAME's todo widget last changed, as far as this gateway saw; None before it changed once."""
        rev = (node.get('widget_revs') or {}).get('todo')
        before = self._todo_revs.get(name)
        if before is None:
            self._todo_revs[name] = (rev, None)
        elif before[0] != rev:
            self._todo_revs[name] = (rev, now)
        return self._todo_revs[name][1]

    def _queue_attention_writes(self, name, node, record, active, now):
        """Changes for NAME's attention record, applied on the next tick. A session out of reach changes nothing:
        its causes look resolved only because nothing is known."""
        if node['state'] == 'unavailable':
            return
        changes = []
        if attention.pruned(record, active, node, now) is not None:
            changes.append(lambda r: attention.pruned(r, active, node, now))
        marks = _milestones(node, record.get('marks') or {}, now)
        if marks:
            changes.append(lambda r: {**r, 'marks': {**(r.get('marks') or {}), **marks}})
        if changes:
            self._attention_writes[name] = changes

    def subtree(self, root, depth=DEPTH):
        """{name: node} for ROOT and its descendants down to DEPTH levels below it."""
        found, level = {}, [root] if root in self.nodes else []
        for d in range(depth + 1):
            following = []
            for name in level:
                if name in found:
                    continue  # a parent loop
                found[name] = {**self.nodes[name], 'depth': d}
                following.extend(c for c in self.nodes[name]['children'] if c in self.nodes)
            level = following
        return found

    def tree(self, root, depth=DEPTH):
        return {'rev': self.rev, 'root': root, 'nodes': self.subtree(root, depth), 'ended': []}

    def subscribe(self, root, depth=DEPTH):
        """A new subscriber and the snapshot it starts from."""
        subscriber = Subscriber(root, depth)
        snapshot = self.tree(root, depth)
        subscriber.sent = {n: json.dumps(node, sort_keys=True) for n, node in snapshot['nodes'].items()}
        subscriber.rev = self.rev
        self.subscribers.add(subscriber)
        return subscriber, snapshot

    def subscribe_all(self):
        """A new subscriber to every session and the snapshot it starts from."""
        subscriber = Subscriber(None, None)
        snapshot = {'rev': self.rev, 'nodes': dict(self.nodes)}
        subscriber.sent = dict(self._texts)
        subscriber.rev = self.rev
        self.subscribers.add(subscriber)
        return subscriber, snapshot

    def unsubscribe(self, subscriber):
        self.subscribers.discard(subscriber)

    def close(self):
        """End every open stream, so a stopping server does not wait on them."""
        for subscriber in list(self.subscribers):
            subscriber.closed = True
            subscriber.wake.set()

    def _diff(self, subscriber):
        nodes, texts = self._watched_nodes(subscriber)
        for name, node in nodes.items():
            text = texts[name]
            if subscriber.sent.get(name) != text:
                subscriber.sent[name] = text
                subscriber.changes[name] = node
        for name in set(subscriber.sent) - set(nodes):
            del subscriber.sent[name]
            subscriber.changes[name] = None
        if subscriber.changes:
            subscriber.rev = self.rev
            subscriber.wake.set()

    def _watched_nodes(self, subscriber):
        """({name: node}, {name: node JSON}) of what SUBSCRIBER shows: every node when it has no root."""
        if subscriber.root is None:
            return self.nodes, self._texts
        nodes = self.subtree(subscriber.root, subscriber.depth)
        return nodes, {n: json.dumps(node, sort_keys=True) for n, node in nodes.items()}

    def publish_action(self, event):
        """Tell every stream showing the action's target session that a prompt was answered."""
        target = str(event.get('target', '')).partition(':')[0]
        for subscriber in list(self.subscribers):
            if target in subscriber.sent:
                self._push(subscriber, 'action', event)

    def publish_link(self, session, ident, created_at):
        """Tell every gateway-wide stream that SESSION queued a local link. The URL stays out:
        a client gets it from links/claim, as the session viewer does."""
        self._publish_all('link', {'session': session, 'id': ident, 'created_at': created_at})

    def publish_attention(self, event):
        """Tell every gateway-wide stream that a session needs the user (the notifier decided it)."""
        self._publish_all('attention', event)

    def _publish_all(self, kind, data):
        for subscriber in list(self.subscribers):
            if subscriber.root is None:
                self._push(subscriber, kind, data)

    @staticmethod
    def _push(subscriber, kind, data):
        subscriber.events.append((kind, data))
        subscriber.wake.set()


def _session_ports(listening, name):
    """NAME's entry in the port scan LISTENING; None when this host can't be scanned."""
    return None if listening is None else listening.get(name, [])


def _attention_settings():
    """(stall seconds, {reason: level} overrides) from Settings → Attention; a bad override keeps the defaults."""
    try:
        levels = settings_registry.parse_attention_levels(settings_registry.get('attention.levels'))
    except ValueError:
        levels = {}
    return settings_registry.get('attention.stall_minutes') * 60, levels


def _write_attention(writes):
    """Apply each session's queued attention record changes; one that fails waits for the next tick to ask again.
    One for a session whose folder is gone, killed since the last tick, is dropped."""
    for name, changes in writes.items():
        for change in changes:
            try:
                store.update_attention(name, change, create=False)
            except FileNotFoundError:
                pass
            except (OSError, ValueError) as exc:
                print('status hub: %s: could not update attention: %s' % (name, exc), flush=True)


def _milestones(node, marks, now):
    """Workflow milestones NODE shows that its record lacks: a question or plan asked, and the newest artifact
    and issue checkpoints (a spike's steps)."""
    found = {}
    for kind in ('question', 'plan'):
        if not marks.get(kind) and any(p.get('type') == kind for p in node.get('prompts') or []):
            found[kind] = now
    for kind in ('artifact', 'issue'):
        newest = max((c.get('at') or 0 for c in attention.checkpoints(node) if c.get('kind') == kind), default=0)
        if newest > (marks.get(kind) or 0):
            found[kind] = newest
    return found


def _prompts(status):
    """The pending prompt records on STATUS's agents."""
    return [a['prompt'] for a in status.get('agents', []) if isinstance(a.get('prompt'), dict)]


def _pane_signals(status):
    """{pane: hook signals} for STATUS's agents that have any."""
    return {a.get('pane'): a['signals'] for a in status.get('agents', []) if isinstance(a.get('signals'), dict)}


def _signal_records(old, new):
    """(event type, fields) for what NEW signals gained over OLD; a new conversation starts from nothing."""
    if old.get('session_id') != new.get('session_id'):
        old = {}
    records = _subagent_records(old.get('subagents') or {}, new.get('subagents') or {})
    compact = new.get('compact') or {}
    if compact.get('count', 0) > (old.get('compact') or {}).get('count', 0):
        records.append(('compact', {'trigger': compact.get('trigger', '')}))
    seen = max((c.get('at', 0) for c in old.get('checkpoints') or []), default=0)
    records += [('checkpoint', {'kind': c.get('kind'), 'text': c.get('text', '')})
                for c in new.get('checkpoints') or [] if c.get('at', 0) > seen]
    for kind, key, field in (('summary', 'summary', 'text'), ('stop_failure', 'stop_failure', 'error')):
        record = new.get(key) or {}
        if record and record.get('at') != (old.get(key) or {}).get('at'):
            records.append((kind, {field: record.get(field, '')}))
    return records


def _subagent_records(old, new):
    """`subagent` started and stopped records from the active lists of two ticks."""
    before = {a.get('id'): a for a in old.get('active') or []}
    after = {a.get('id'): a for a in new.get('active') or []}
    records = [('subagent', {'action': 'started', 'id': i, 'agent_type': a.get('type', '')})
               for i, a in after.items() if i not in before]
    if new.get('done', 0) > old.get('done', 0):
        records += [('subagent', {'action': 'stopped', 'id': i, 'agent_type': a.get('type', '')})
                    for i, a in before.items() if i not in after]
    return records


def _labels(prompt):
    """{choice id: label} and every question option's label: what the digest may name when the user
    picked one. Free text the user typed never matches these, so it is never repeated."""
    choices = {c['id']: c.get('label', '') for c in prompt.get('choices') or [] if isinstance(c, dict) and 'id' in c}
    options = [o.get('label', '') for q in (prompt.get('question') or {}).get('questions') or []
               for o in q.get('options') or [] if isinstance(o, dict)]
    return {'choices': choices, 'options': options}


def _new_starts(before, now):
    """The (name, uid) keys in NOW that BEFORE lacks. A key whose name BEFORE had with no uid only gained the uid a
    session is given lazily, so it is the same session, not a new one."""
    unnamed = {name for name, uid in before if not uid}
    return {k for k in now - before if k[0] not in unnamed}


def _stall_input(name, status, pr, parent, waiting=False):
    """What stalls.Tracker needs of child NAME: its status, its PRs, whether it WAITS on a wait or watch, and lookups for whether it reported done and
    whether it messaged PARENT since a time. PARENT's inbox is read on this gateway, so a PM on a managed target
    never sees a message there."""
    return {'status': status, 'prs': _prs(pr), 'waiting': waiting,
            'reported': lambda: bool(store.read_attention(name)['marks'].get('report')),
            'messaged_since': lambda since: any(m['from']['session'] == name and m['at'] > since for m in messages.inbox(parent))}


def _count_spooled(spooled, statuses, metas):
    """Count each session's spooled telemetry counters with what only the gateway knows: its role and the
    model family it runs on now."""
    roles = stats.roles(metas)
    for name, records in spooled.items():
        if records:
            stats.count_spooled(records, {'role': roles.get(name, 'worker'), 'family': _current_family(name, statuses.get(name))})


def _current_family(name, status):
    """The family of the model the session's last turn used, else the one it was launched with."""
    summary = (status or {}).get('usage')
    model = summary.get('model') if isinstance(summary, dict) else None
    if model:
        return usage.family(model)
    launched = store.read_launch(store.session_dir(name))
    return stats.launch_family(launched['agent'] or _newest_agent(status), launched['model'])


def _newest_agent(status):
    agents = (status or {}).get('agents') or []
    return max(agents, key=lambda a: a.get('updated_at') or 0).get('agent') if agents else None


def _launch_models(name):
    """The model the session's agent was launched with, as the hooks recorded it (it carries [1m] for the extended window)."""
    return ((agent_state.read_resume(name) or {}).get('model') or '',)


def _with_model(name, status, provider):
    """STATUS with the `model` its cards name; a status with none to name is left as it is, as for `provider`."""
    model = _shown_model(name, status, provider)
    return {**status, 'model': model} if model else status


def _shown_model(name, status, provider):
    """{id, via} of the model NAME's agent runs on now (its latest usage), else of the one it was started with,
    with what serves it. None for a session with no agent or no known model."""
    now = (status.get('usage') or {}).get('model')
    running = _running_agent(status)
    launched = {} if now and running else store.read_launch(store.session_dir(name))
    agent = running or _agent_kind(launched.get('agent'))
    model = agent and (now or (provider or {}).get('model') or _launch_model_of(launched, agent))
    return {'id': str(model), 'via': _served_by(agent, provider)} if model else None


def _running_agent(status):
    """Claude comes first: a Codex or Pi it runs as a tool must not name its session."""
    kinds = {a.get('agent') for a in status.get('agents', [])}
    return next((kind for kind in ('claude', 'codex', 'pi') if kind in kinds), '')


def _agent_kind(recorded):
    return recorded if recorded in ('claude', 'codex', 'pi') else ''


def _launch_model_of(launched, agent):
    """Another agent's launch model says nothing about the one running now."""
    return launched.get('model') if launched.get('agent') in ('', agent) else ''


def _served_by(agent, provider):
    if provider:
        return provider['label']
    return {'codex': 'Codex plan', 'pi': 'Pi login'}.get(agent, 'Claude plan')


async def _warmed(ident, login_remote, target):
    """Whether provider IDENT's model list was read within WARM_TIMEOUT. A failure is logged: the chip goes without
    the model's window and prices until a later ask reads it."""
    try:
        result = await asyncio.wait_for(provider_models.list_models(ident, WARM_TIMEOUT, login_remote, target=target),
                                        WARM_TIMEOUT)
    except Exception as exc:
        result = {'error': str(exc) or type(exc).__name__}
    if 'error' in result:
        print('status hub: model list of %s: %s' % (ident, result['error']), flush=True)
    return 'error' not in result


def _backed_off(previous, now):
    """(time before which a provider isn't asked again, the wait) after a failed ask: WARM_EVERY, then twice the
    previous wait, up to WARM_MAX."""
    wait = min(WARM_MAX, previous[1] * 2) if previous and previous[1] else WARM_EVERY
    return now + wait, wait


def _context_high(status, was):
    """Whether the session's context is past context_high; WAS, the last answer, while it is out of reach."""
    if status.get('state') == 'unavailable':
        return was
    return (status.get('usage') or {}).get('level') == 'high'


def _relevelled(name, status, levels):
    """STATUS of remote session NAME with its usage levelled by the gateway's LEVELS (warn, high, window). The
    helper levels it with the default thresholds and does not know the launch model, which the gateway recorded
    at the spawn. The summary comes from the target, so one without a numeric context is left alone."""
    summary = status.get('usage')
    if not (isinstance(summary, dict) and isinstance(summary.get('context'), (int, float))):
        return status
    launched = store.read_launch(store.session_dir(name))['model']
    return {**status, 'usage': usage.levelled(summary, *levels, hints=(launched,))}


def _session_provider(record, registry):
    """{id, label, model, billing} of the provider a session runs on, or None for the plan. RECORD is the
    provider the gateway's entry keeps for the session (Runtime._record_provider), never its spawn.json, which
    its agent can write; REGISTRY is providers.load(). A provider since removed from Settings still shows by its id."""
    ident = (record or {}).get('provider')
    if not isinstance(ident, str) or not ident:
        return None
    config = registry.get(ident) or {}
    return {'id': ident, 'label': config.get('label') or ident, 'model': record.get('model') or '',
            'billing': provider_models.billing(config) if config else 'none'}


def _with_provider(status, provider, config, target):
    """STATUS with the session's PROVIDER, and its usage priced by the cached model list of the provider's
    Settings entry CONFIG, as read on TARGET: the model's window, and a cost only where the provider bills per token."""
    summary = status.get('usage')
    if isinstance(summary, dict) and isinstance(summary.get('context'), (int, float)):
        def pricing_of(model):
            return provider_models.cached(provider['id'], config, model, target) if config else None

        status = {**status, 'usage': usage.priced(summary, pricing_of(provider['model']), pricing_of)}
    return {**status, 'provider': provider}


def _list_wanted(entry, config, provider, target):
    """Whether the hub should read the provider's model list in the background: it is in Settings and not cached,
    and a list on a remote TARGET has a connected session there to be for."""
    if not config or (target and entry['connection'] != 'connected'):
        return False
    return not provider_models.fresh(provider['id'], config, target)


def usage_chip(usage):
    """What the rail needs of a session's usage: context size, cache lifetime, the time of the last turn and the cost
    level, and on a provider the model's window, the cost so far and how the provider bills.
    A Codex or Pi session also gets `agent` and the window it reported."""
    if not isinstance(usage, dict):
        return None
    chip = {k: usage.get(k) for k in ('context', 'ttl', 'last_at', 'level', 'pct', 'turn_cost')}
    if usage.get('agent') in ('codex', 'pi'):
        chip.update({k: usage.get(k) for k in ('agent', 'window')})
    if usage.get('billing'):
        chip.update({k: usage.get(k) for k in ('window', 'cost', 'billing')})
    return chip


def _signals_chip(signals):
    """An agent's hook signals for the node, without the conversation id they are keyed by; None when it has none."""
    if not isinstance(signals, dict):
        return None
    return {k: v for k, v in signals.items() if k != 'session_id'} or None


def _prs(pr):
    """Every PR of a session (a summary written before `prs` existed counts as its one PR)."""
    if not isinstance(pr, dict):
        return []
    return pr.get('prs') or [pr]


def _parents(metas):
    """Names that have a valid child link: the PMs. Only they hear of a child's high context, since a worker's
    agent auto-compacts."""
    return {store.parent_session(m) for m in metas.values() if store.parent_session(m) and store.link_valid(m)}


def _node(name, entry, status, meta, parent, parent_gone, children, pr, last_open=0, link_ids=(), counts=None, waits=None):
    agents = [{'pane': a.get('pane'), 'agent': a.get('agent'), 'state': a.get('state'), 'since': a.get('since'),
               'version': a.get('version') or '', 'signals': _signals_chip(a.get('signals'))}
              for a in status.get('agents', [])]
    prompts = _prompts(status)
    stamps = [a.get('updated_at', a.get('since')) for a in status.get('agents', [])]
    stamps = [s for s in stamps if isinstance(s, (int, float))]
    return {'name': name, 'uid': meta.get('uid', ''), 'title': meta.get('title', ''), 'parent': parent, 'parent_gone': bool(parent_gone),
            'kind': meta.get('kind', ''), 'handoff': meta.get('handoff', 'on'),
            'auto_nudge': bool(meta.get('auto_nudge')), 'auto_approve_plans': bool(meta.get('auto_approve_plans')), 'children': children, 'environment': entry['environment'], 'connection': entry['connection'],
            'state': status.get('state', 'unavailable'), 'stuck': status.get('stuck'), 'agents': agents,
            'prompts': prompts, 'unread': status.get('unread', 0),
            'last_activity_at': max(stamps) if stamps else None, 'branch': status.get('branch') or '', 'usage': usage_chip(status.get('usage')), 'provider': status.get('provider'), 'model': status.get('model'), 'typing': bool(status.get('typing')),
            'typing_by': list(status.get('typing') or []),
            'ports': listen_ports.clean(status.get('ports')),
            'last_remote_open': last_open, 'links': len(link_ids), 'link_ids': list(link_ids),
            'pr': pr if isinstance(pr, dict) else None, 'prs': _prs(pr), 'work_item': work_items.resolve(meta.get('work_item'), pr, status.get('branch')), 'ended_at': None, 'ci_wait': (waits or {}).get('ci_wait'), 'waiting_on': (waits or {}).get('waiting_on'),
            'holding': bool((waits or {}).get('holding')), **_widget_badges(counts)}


def _wait_nodes(now):
    """session -> what its active waits and watches show on its node: `ci_wait` (its oldest pending wait on CI as
    {ref, since, sha}: a `devbox wait-ci`, or a watch of a PR until it is green or red) and `waiting_on` (its oldest
    watch of a PR until it merges, or of a child, as {ref, kind, since}). A watch of a workflow run shows neither but
    still counts as holding. An expired wait is not active."""
    found = {}
    for session, wait in sorted(ci_waits.all_waits(), key=lambda item: item[1].get('since', 0), reverse=True):
        if not ci_waits.active(wait, now):
            continue
        shown = found.setdefault(session, {'holding': True})
        if _waits_on_ci(wait):
            shown['ci_wait'] = {'ref': wait['ref'], 'since': wait.get('since'), 'sha': wait.get('sha') or ''}
        if _holds_for(wait):
            shown['waiting_on'] = {'ref': wait['ref'], 'kind': ci_waits.kind(wait), 'since': wait.get('since')}
    return found


def _waits_on_ci(wait):
    return ci_waits.kind(wait) in ('pr', 'commit') and ci_waits.until(wait) in ('ci', 'green', 'red')


def _holds_for(wait):
    """A child holding for another PR to merge, or for another session."""
    return (ci_waits.kind(wait) == 'pr' and ci_waits.until(wait) == 'merged') or ci_waits.kind(wait) == 'child'


def _widget_badges(counts):
    """The rail's and cards' widget badges: open needs, todo {done, total}, blocked todos, and
    each widget's rev so a page knows which widget to fetch again."""
    counts = counts or {}
    return {'needs_open': counts.get('needs_open', 0), 'todo': counts.get('todo'),
            'blockers': counts.get('blockers', 0), 'widget_revs': counts.get('widget_revs', {})}
