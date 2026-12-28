"""`devbox succeed`: hand a session over to a fresh successor, then end it.

The successor starts at the same level of the tree (the old session's parent, or the top level), in the
same environment and directory, with a hand-off document as its first prompt. The old session's live
children move to it at once: the parent being replaced is the one asking, so they don't have to consent.
The old session ends when the successor's agent reports in, or after a timeout; its kill hands Needs-me
items and unread messages to the successor, and the recorded succession redirects later messages and the
old dashboard page (store.successor_of).
"""
import asyncio
import re
import time

from devbox.agents import agent_state
from devbox.store import devbox_store as store
from devbox.store import providers
from devbox.widgets import journal
from devbox.messaging import message_router
from devbox.messaging import messages
from devbox.ci import pr_watcher
from devbox.widgets import widgets
from devbox.runtime import spawn as child_session

START_TIMEOUT = 180  # seconds the old session waits for its successor's agent before ending anyway
MAX_START_TIMEOUT = 3600
SYNC_TIMEOUT = 5  # seconds one remote meta mirror may take; the poll repeats it anyway
SPAWN_FIELDS = ('name', 'agent', 'model', 'effort', 'permission_mode', 'provider')


async def succeed(rt, caller, args):
    """Hand CALLER over to a new session. Returns {successor, url, parent, moved, failed, timeout}: MOVED
    are the children that now belong to the successor, FAILED the ones whose link could not be rewritten
    (the old session's kill re-homes them to the successor too)."""
    timeout = _start_timeout(args.get('timeout'))
    _claim(rt, caller)
    try:
        heir = await _spawn_successor(rt, caller, args)
    except BaseException:
        rt.succeeding.discard(caller)
        raise
    name = heir['name']
    _carry_over(caller, name)
    moved, failed = _reparent_children(rt, caller, name)
    _record(caller, name)
    await _sync_metas(rt, [name, *moved])
    _end_when_started(rt, caller, name, timeout)
    return {'successor': name, 'url': heir['url'], 'parent': heir['parent'], 'moved': moved, 'failed': failed,
            'timeout': timeout, **({'warning': heir['warning']} if heir.get('warning') else {})}


def _start_timeout(value):
    try:
        seconds = float(START_TIMEOUT if value in (None, '') else value)
    except (TypeError, ValueError):
        raise ValueError('timeout must be a number of seconds') from None
    if not 0 < seconds <= MAX_START_TIMEOUT:
        raise ValueError('timeout must be more than 0 and at most %d seconds' % MAX_START_TIMEOUT)
    return seconds


def _claim(rt, caller):
    """Refuse a scratch shell and a second hand-over of the same session; mark CALLER as handing over.
    No await between the check and the mark, so two requests cannot both pass."""
    if store.read_meta(caller)['kind'] == 'shell':
        raise ValueError('A scratch shell belongs to its session; hand over that session instead')
    if caller in rt.succeeding:
        raise ValueError('%s is already handing over to a successor' % caller)
    rt.succeeding.add(caller)


async def _spawn_successor(rt, caller, args):
    """Start the successor beside CALLER: same parent link (or none), environment and directory, and by
    default the same agent and provider. The spawn limit is skipped, since CALLER's ending frees its place."""
    if not rt.on_recorded_target(caller):
        raise ValueError('The environment of %s now points elsewhere; its successor would start on another host. '
                         'Hand over by hand, or point the environment back first' % caller)
    meta = store.read_meta(caller)
    link = meta['parent'] if store.link_valid(meta) and store.parent_session(meta) in rt.sessions else ''
    parent, _, pane = link.partition(':')
    entry = rt.sessions[caller]
    spec = {k: args[k] for k in SPAWN_FIELDS if args.get(k)}
    spec.setdefault('agent', _agent_of(rt, caller))
    spec.setdefault('name', successor_name(caller, set(rt.sessions) | set(store.successions())))
    spec.update(environment=entry['environment'], cwd=entry['cwd'], pane=pane,
                prompt=handoff_document(rt, caller, spec['name'], args.get('notes')))
    provider = None if spec.get('provider') or spec['agent'] != 'claude' else _recorded_provider(rt, caller)
    if not provider and spec['agent'] == 'claude':
        spec.setdefault('provider', providers.PLAN)  # a plan session's successor stays off a default_provider
    return await rt.spawn(parent or None, spec, check_limit=False, provider=provider, panes=entry.get('panes'))


def _recorded_provider(rt, caller):
    """The provider CALLER was spawned on, once its record matches the Settings entry (see provider_of); None for
    the plan. The gateway's entry has it; a local session from before the entry kept it has only its spawn.json."""
    entry = rt.sessions[caller]
    recorded = entry.get('provider') or (agent_state.read_spawn(caller) if entry['target']['type'] == 'local' else {})
    return child_session.provider_of(recorded)


def _agent_of(rt, name):
    """The kind of NAME's running agent (claude or codex), claude when none is known."""
    kinds = [a.get('agent') for a in rt.status(name).get('agents', [])]
    return next((k for k in kinds if k in child_session.AGENTS), 'claude')


def successor_name(name, taken):
    """The first free `<base>-<n>` from 2 up, where base is NAME without a trailing `-<digits>`, so
    pm-web hands over to pm-web-2 and pm-web-2 to pm-web-3."""
    base = re.sub(r'-\d+$', '', name)[:59] or name[:59]
    for n in range(2, 1000):
        candidate = '%s-%d' % (base, n)
        if candidate not in taken and candidate != name:
            return candidate
    raise ValueError('no free successor name; pass --name')


def handoff_document(rt, caller, heir, notes=None):
    """The successor's first prompt: CALLER's status block, its children with their state, work item and
    PR, its open Needs-me items, CALLER's own NOTES, and what to do first."""
    parts = ['You are `%s`, taking over from devbox session `%s`. It handed its work to you and ends once you '
             'have started. Its children are now yours.' % (heir, caller),
             '## Status from %s\n\n%s' % (caller, journal.status_text(_status(caller)) or 'No status block written.'),
             '## Children (now yours)\n\n' + ('\n'.join(_child_line(rt, c) for c in _live_children(rt, caller)) or 'None.')]
    needs = [i for i in widgets.read(caller, 'needs')['items'] if i.get('state') == 'open']
    if needs:
        parts.append('## Open Needs-me items (they move to you when %s ends)\n\n' % caller
                     + '\n'.join('- %s' % i.get('text', i['id']) for i in needs))
    if (notes or '').strip():
        parts.append('## Notes from %s\n\n%s' % (caller, notes.strip()))
    parts.append('## Start here\n\n1. Run `devbox handoff show` for this status block and the journal.\n'
                 '2. Check in on each child before anything else: look at its PR state (listed above) and its '
                 'pending prompts (`devbox prompts`), then message it with `devbox msg send --to <child> --kind question "..."`: '
                 'say you are its parent now and ask where its ticket stands.\n'
                 '3. Carry on from the status block\'s next steps.')
    return '\n\n'.join(parts)


def _status(name):
    return journal.status_item(widgets.read(name, 'status')['items'])


def _live_children(rt, name):
    return [c for c in store.children(name) if c in rt.sessions]


def _child_line(rt, child):
    """`- child: state · work item · PR` for the hand-off document."""
    work = store.read_meta(child).get('work_item') or {}
    details = [rt.status(child)['state'], work.get('key') and '%s %s' % (work['key'], work.get('title') or ''),
               pr_watcher.pr_for(child)]
    return '- %s: %s' % (child, ' · '.join(str(d).strip() for d in details if d))


def _carry_over(caller, heir):
    """Give HEIR CALLER's status block and work item, note the hand-over in both journals, and start
    HEIR's digest. Best effort: the hand-off document already carries the same facts."""
    try:
        status = _status(caller)
        if status:
            widgets.set_items(heir, 'status', [{'id': widgets.STATUS_ID, **{k: status.get(k, '') for k in journal.STATUS_FIELDS}}],
                              widgets.actor(caller))
        work = store.read_meta(caller)['work_item']
        if work:
            store.update_meta(heir, {'work_item': work})
        _note(caller, 'Handed over to %s: its children moved there.' % heir, caller)
        _note(heir, 'Took over from %s, with its children.' % caller, caller)
        messages.start_digest(heir, time.time())
    except (OSError, ValueError) as exc:
        print('Could not carry %s over to %s: %s' % (caller, heir, exc), flush=True)


def _note(name, text, by):
    widgets.patch(name, 'journal', [{'op': 'add', 'fields': {'type': 'handoff', 'text': text}}], widgets.actor(by))


def _reparent_children(rt, caller, heir):
    """Link each of CALLER's live children under HEIR. Returns (moved, failed); a failure is logged and
    the rest go on. Pending adoption requests that name CALLER are dropped."""
    moved, failed = [], []
    for child in _live_children(rt, caller):
        if child != heir:
            (moved if _reparent(rt, child, caller, heir) else failed).append(child)
    rt.membership_requests = {i: r for i, r in rt.membership_requests.items() if caller not in (r['child'], r['parent'])}
    return moved, failed


def _reparent(rt, child, caller, heir):
    try:
        store.set_parent(child, heir)
    except (OSError, ValueError) as exc:
        print('Could not move %s to %s: %s' % (child, heir, exc), flush=True)
        return False
    rt._log_membership('reparented', child, heir, caller, 'succession', **{'from': caller, 'to': heir})
    return True


def _record(caller, heir):
    """Record the succession for the redirects; without it the children still moved, so go on."""
    try:
        store.record_succession(caller, heir)
    except (OSError, ValueError) as exc:
        print('Could not record that %s succeeded %s: %s' % (heir, caller, exc), flush=True)


async def _sync_metas(rt, names):
    """Mirror the new links to remote targets together, each bounded; the poll repeats any that fail."""
    async def one(name):
        try:
            await asyncio.wait_for(rt.sync_meta(name), SYNC_TIMEOUT)
        except Exception as exc:  # the gateway's meta.json is the truth; the mirror catches up on the next poll
            print('Meta for %s not mirrored yet: %s' % (name, exc), flush=True)
    await asyncio.gather(*(one(n) for n in names))


def _end_when_started(rt, caller, heir, timeout):
    task = asyncio.get_running_loop().create_task(end_when_started(rt, caller, heir, timeout))
    rt._deferred.add(task)
    task.add_done_callback(rt._deferred.discard)


POLL_SECONDS = 1


async def end_when_started(rt, caller, heir, timeout):
    """End CALLER once HEIR's agent has reported in, or after TIMEOUT seconds. When HEIR has ended
    first, CALLER keeps running and is told so."""
    try:
        started = await _wait_started(rt, heir, timeout)
        if caller not in rt.sessions:
            return
        if heir not in rt.sessions:
            await _tell_heir_gone(rt, caller, heir)
            return
        if not started:
            print('%s did not report in within %ds; ending %s anyway' % (heir, timeout, caller), flush=True)
        await rt.kill(caller, by=caller, heir=heir)
    except Exception as exc:  # a background task: report, never raise into the loop
        print('Could not end %s after handing over to %s: %s' % (caller, heir, exc), flush=True)
    finally:
        rt.succeeding.discard(caller)


async def _wait_started(rt, heir, timeout):
    """True once HEIR's status shows an agent; False on timeout or when HEIR is gone."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while heir in rt.sessions and not rt.status(heir)['agents']:
        if loop.time() >= deadline:
            return False
        await asyncio.sleep(POLL_SECONDS)
    return heir in rt.sessions


async def _tell_heir_gone(rt, caller, heir):
    body = ('Your successor %s ended before it started, so this session keeps running. The children it took '
            'were re-homed when it ended; run devbox-msg who to see where they are.' % heir)
    try:
        await message_router._route(rt, pr_watcher.SENDER, caller, None, 'blocker', body)
    except (OSError, ValueError, RuntimeError) as exc:
        print('Could not tell %s that %s ended: %s' % (caller, heir, exc), flush=True)
