"""`devbox needs` and the needs_* MCP tools: the user's Needs-me list over the `needs` widget.

The logic runs on the agent's side as a few `widget` operations (local socket or relay), so a
remote session needs nothing new on the gateway. CALL is cli.widget_request's shape:
call(action, session=None, **args) -> the operation's result, as the calling session.

An item is named ID (the caller's own) or SESSION/ID (one in the caller's subtree). Items that
share a `key` are one thing to do: closing one closes every open item with that key in the
caller's subtree, and each adder is told.
"""
from devbox.messaging import widgets

STATES = ('done', 'dismissed')


def add(call, text, kind=None, link=None, command=None, key=None, note=None):
    """Add an item to the caller's list; returns it."""
    fields = {k: v for k, v in (('text', text), ('kind', kind), ('link', link), ('command', command),
                                ('key', key), ('note', note)) if v not in (None, '')}
    return call('patch', widget='needs', ops=[{'op': 'add', 'fields': fields}])['changes'][0]['after']


def items(call, subtree=False, everything=False):
    """The caller's items (with SUBTREE, every live descendant's too, tagged with session),
    open ones only unless EVERYTHING."""
    doc = call('get', widget='needs', scope='subtree' if subtree else None)
    found = doc['items'] if subtree else [{**i, 'session': None} for i in doc['items']]
    return found if everything else [i for i in found if i.get('state') == 'open']


def close(call, caller, ref, state='done', note=None):
    """Mark REF done (or dismissed), and with it every open item sharing its key in CALLER's
    subtree. Returns the items closed, each tagged with its session."""
    if state not in STATES:
        raise ValueError('state must be done or dismissed')
    session, item_id = parse_ref(ref, caller)
    everything = items(call, subtree=True, everything=True)
    target = _find(everything, session, item_id)
    group = [target] + [i for i in everything if _same_key(i, target) and i is not target and i.get('state') == 'open']
    fields = {'state': state, **({'note': note} if note else {})}
    return _update_each(call, group, fields)


def _update_each(call, group, fields):
    """Update every item of GROUP (once each) at the version read, one patch per session. Returns the items
    as stored. A stale item raises a ValueError naming it and the updates that already went through,
    since sessions commit one after another."""
    done, updated = [], []
    for owner, members in _by_session(_unique(group)).items():
        try:
            result = call('patch', session=owner, widget='needs',
                          ops=[{'op': 'update', 'id': i['id'], 'base_v': i['v'], 'fields': fields} for i in members])
        except (widgets.ItemConflict, RuntimeError) as exc:  # the CLI and relay turn a conflict into a RuntimeError
            raise ValueError('%s in %s (%s). Already updated: %s. Read the list again and retry'
                             % (_conflicting(exc, owner), owner, exc, ', '.join(done) or 'none')) from exc
        done.extend('%s/%s' % (owner, i['id']) for i in members)
        updated.extend(_persisted(owner, members, result))
    return updated


def _conflicting(exc, owner):
    """SESSION/ID of the item a conflict names, or the session alone when only its message survived."""
    return '%s/%s' % (owner, exc.item_id) if isinstance(exc, widgets.ItemConflict) else owner


def _unique(group):
    """GROUP without repeats (the same item named twice, or as ID and SESSION/ID)."""
    return list({(i['session'], i['id']): i for i in group}.values())


def _persisted(owner, members, result):
    """MEMBERS as the widget store now holds them (stamped version, done_at, updated_by), tagged with OWNER."""
    now = {i['id']: i for i in result['items']}
    return [{**now.get(i['id'], i), 'session': owner} for i in members]


def merge(call, caller, refs, key=None):
    """Give the items REFS one shared key (KEY, else one of theirs, else a new one), so they
    show as one row and one tick closes them all. Returns the key."""
    if len(refs) < 2:
        raise ValueError('merge needs two or more items')
    everything = items(call, subtree=True, everything=True)
    group = [_find(everything, *parse_ref(ref, caller)) for ref in refs]
    key = key or next((i['key'] for i in group if i.get('key')), None) or 'merge:%s/%s' % (group[0]['session'], group[0]['id'])
    _update_each(call, group, {'key': key})  # members already under KEY are in the patch too, so a rekey since the read conflicts
    return key


def parse_ref(ref, caller):
    """(session, id) for ID or SESSION/ID."""
    session, sep, item_id = str(ref).rpartition('/')
    session = session if sep else caller
    if not session or not widgets.ID_RE.match(item_id):
        raise ValueError('name an item as ID or SESSION/ID, e.g. n3 or core-13/n3')
    return session, item_id


def ref(item, caller):
    """How to name ITEM from CALLER: its id, or SESSION/ID for another session's."""
    return item['id'] if item.get('session') in (None, caller) else '%s/%s' % (item['session'], item['id'])


def _find(everything, session, item_id):
    found = next((i for i in everything if i['session'] == session and i['id'] == item_id), None)
    if found is None:
        raise ValueError('no needs item %s/%s in your subtree' % (session, item_id))
    return found


def _same_key(item, target):
    return bool(target.get('key')) and item.get('key') == target['key']


def _by_session(group):
    owners = {}
    for item in group:
        owners.setdefault(item['session'], []).append(item)
    return owners


def lines(found, caller):
    """`devbox needs list` as text: one line per item, its link, command and key indented below."""
    if not found:
        return ['Nothing needs the user.']
    out = []
    for item in found:
        box = {'open': '[ ]', 'done': '[x]', 'dismissed': '[-]'}.get(item.get('state'), '[?]')
        out.append('%-14s %s %-6s %s' % (ref(item, caller), box, item.get('kind', 'do'), item.get('text', '')))
        out.extend('    %s: %s' % (k, item[k]) for k in ('link', 'command', 'key', 'note') if item.get(k))
        if item.get('handed_from'):
            out.append('    from: %s (ended)' % item['handed_from'].get('session'))
    return out
