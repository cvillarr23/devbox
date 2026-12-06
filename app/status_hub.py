"""Every session's status, computed once per second and shared by every reader.

The poll loop calls `StatusHub.tick`. One tick walks /proc once (on a worker thread), reads
each local session's agent records (with their pending prompts), unread count and branch,
and merges the remote snapshots the poll loop already holds. `Runtime.status`, the notifier, the nudger and
the PM tree all read the result, so their cost no longer grows with open tabs or children.

A PM's subtree is served as a snapshot (`tree`) and as a stream of patches to subscribers:
a patch carries only the whole nodes that changed since that subscriber's last event.
"""
import asyncio
import json
import time
from pathlib import Path

import agent_process
import devbox_store as store
import message_router
import messages

DEPTH = 2           # default subtree depth below the root
STALE = 5           # seconds after the last good tick when readers stop trusting the cache
LOG_EVERY = 60      # seconds between two logged tick failures
MAX_STREAMS = 64    # open event streams, all PM pages together
UNAVAILABLE = {'state': 'unavailable', 'agents': []}


def public_status(status):
    """The /status shape: the branch is for the tree only."""
    return {k: v for k, v in status.items() if k not in ('branch', 'typing')}


class Subscriber:
    """One open stream. `changes` coalesces node updates until the stream writes them."""

    def __init__(self, root, depth):
        self.root, self.depth = root, depth
        self.sent = {}      # name -> the node JSON this subscriber last received
        self.changes = {}   # name -> node, or None for a node that left the subtree
        self.actions = []
        self.rev = 0
        self.closed = False  # the server is stopping: end the stream
        self.wake = asyncio.Event()

    def take(self):
        """(rev, changed nodes, actions) not yet written, clearing them."""
        changes, actions = self.changes, self.actions
        self.changes, self.actions = {}, []
        self.wake.clear()
        return self.rev, changes, actions


class StatusHub:
    def __init__(self, runtime):
        self.runtime = runtime
        self.statuses = {}   # name -> status, with branch
        self.metas = {}      # name -> meta.json, as of the last tick
        self.nodes = {}      # name -> tree node without depth
        self._texts = {}     # name -> JSON of nodes[name], to detect changes
        self.rev = 0
        self.subscribers = set()
        self._pr = (None, {})  # (pr-status.json mtime, its contents)
        self.ticked_at = None  # monotonic time of the last good tick
        self._logged_at = None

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
        """One tick; a failure is logged (at most once a minute) and leaves the cache to go stale."""
        try:
            await self._tick()
        except Exception as exc:
            now = time.monotonic()
            if self._logged_at is None or now - self._logged_at >= LOG_EVERY:
                self._logged_at = now
                print('status hub: tick failed: %s: %s' % (type(exc).__name__, exc), flush=True)
            return
        self.ticked_at = time.monotonic()

    async def _tick(self):
        rt = self.runtime
        entries = {n: {'local': e['target']['type'] == 'local', 'cwd': e.get('cwd', ''),
                       'environment': e.get('environment', ''), 'connection': e.get('connection', '')}
                   for n, e in rt.sessions.items()}
        remote_states = dict(rt.remote_states)
        statuses, metas, prs = await asyncio.to_thread(self._compute, entries, remote_states)
        self._update(entries, statuses, metas, prs)

    def _compute(self, entries, remote_states):
        """Worker thread: one /proc walk for every local session, then file reads only."""
        local = [n for n, e in entries.items() if e['local']]
        discovered = agent_process.processes() if local else []
        statuses, metas = {}, {}
        for name, entry in entries.items():
            try:
                if entry['local']:
                    status = store.session_status(name, discovered)
                    status = {**status, 'unread': messages.unread_count(name),
                              'branch': store.session_branch(status, entry['cwd'])}
                else:
                    # A helper without the prompts and branch features sends neither: show none.
                    status = {'branch': '', **remote_states.get(name, UNAVAILABLE)}
                    status['unread'] = status.get('unread', 0) + message_router.queued_count(name)
                status['typing'] = bool(store.typing_held(name))  # the lease lives in the gateway's store
                metas[name] = store.read_meta(name)
            except Exception as exc:  # one broken session must not stop the others
                print('status hub: %s: %s' % (name, exc), flush=True)
                if name in self.statuses:
                    statuses[name], metas[name] = self.statuses[name], self.metas.get(name, {})
                continue
            statuses[name] = status
        return statuses, metas, self._read_prs()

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

    def _update(self, entries, statuses, metas, prs):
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
                pending[request['session']] = pending.get(request['session'], 0) + 1
        nodes = {}
        for name, status in statuses.items():
            meta = metas.get(name, {})
            parent = store.parent_session(meta)
            nodes[name] = _node(name, entries[name], status, meta, parent,
                                parent and meta.get('kind') != 'shell' and (parent not in entries or not store.link_valid(meta)),
                                sorted(children.get(name, [])), prs.get(name),
                                last_opens.get(name, 0), pending.get(name, 0))
        texts = {n: json.dumps(node, sort_keys=True) for n, node in nodes.items()}
        self.statuses, self.metas = statuses, metas
        if texts != self._texts:
            self.rev += 1
            self.nodes, self._texts = nodes, texts
            for subscriber in list(self.subscribers):
                self._diff(subscriber)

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
        requests = [r for r in getattr(self.runtime, 'membership_requests', {}).values() if r['parent'] == root]
        return {'rev': self.rev, 'root': root, 'nodes': self.subtree(root, depth), 'ended': [], 'requests': requests}

    def subscribe(self, root, depth=DEPTH):
        """A new subscriber and the snapshot it starts from."""
        subscriber = Subscriber(root, depth)
        snapshot = self.tree(root, depth)
        subscriber.sent = {n: json.dumps(node, sort_keys=True) for n, node in snapshot['nodes'].items()}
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
        nodes = self.subtree(subscriber.root, subscriber.depth)
        for name, node in nodes.items():
            text = json.dumps(node, sort_keys=True)
            if subscriber.sent.get(name) != text:
                subscriber.sent[name] = text
                subscriber.changes[name] = node
        for name in set(subscriber.sent) - set(nodes):
            del subscriber.sent[name]
            subscriber.changes[name] = None
        if subscriber.changes:
            subscriber.rev = self.rev
            subscriber.wake.set()

    def publish_action(self, event):
        """Tell every stream showing the action's target session that a prompt was answered."""
        target = str(event.get('target', '')).partition(':')[0]
        for subscriber in list(self.subscribers):
            if target in subscriber.sent:
                subscriber.actions.append(event)
                subscriber.wake.set()


def _node(name, entry, status, meta, parent, parent_gone, children, pr, last_open=0, links=0):
    agents = [{'pane': a.get('pane'), 'agent': a.get('agent'), 'state': a.get('state'), 'since': a.get('since')}
              for a in status.get('agents', [])]
    prompts = [a['prompt'] for a in status.get('agents', []) if isinstance(a.get('prompt'), dict)]
    stamps = [a.get('updated_at', a.get('since')) for a in status.get('agents', [])]
    stamps = [s for s in stamps if isinstance(s, (int, float))]
    return {'name': name, 'title': meta.get('title', ''), 'parent': parent, 'parent_gone': bool(parent_gone),
            'kind': meta.get('kind', ''), 'children': children, 'environment': entry['environment'], 'connection': entry['connection'],
            'state': status.get('state', 'unavailable'), 'agents': agents,
            'prompts': prompts, 'unread': status.get('unread', 0),
            'last_activity_at': max(stamps) if stamps else None, 'branch': status.get('branch') or '', 'typing': bool(status.get('typing')),
            'last_remote_open': last_open, 'links': links,
            'pr': pr if isinstance(pr, dict) else None, 'work_item': None, 'todo': None, 'ended_at': None}
