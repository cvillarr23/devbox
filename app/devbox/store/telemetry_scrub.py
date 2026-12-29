"""Turn raw measurements into catalog-safe values, and check a rollup row once more before it is sent.

The catalog says what a row may hold; this module is the last check on what it does hold. `scan` drops a
whole row on any match and never redacts and sends. Gateway only, so it is not in the remote helper bundle.
Standard library, `redact` and the catalog only.
"""
import getpass
import re
import socket
from bisect import bisect_left
from collections import namedtuple

from devbox import redact
from devbox import usage
from devbox.store import counter_spool
from devbox.store import telemetry_catalog as catalog

OTHER = 'other'
EXTERNAL = '<external>'
LOCAL_SKILL = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,99}')  # a skill's name as this install keeps it
MIN_IDENTITY = 3  # a shorter user or host name would match inside ordinary values

Frame = namedtuple('Frame', 'hash location')


# Bucketing.

def bucket_index(value, edges):
    """The index of the bucket VALUE falls in: 0 up to the first edge, len(EDGES) above the last.
    A value on an edge falls in the lower bucket, as in the rollup."""
    return bisect_left(edges, value)


def histogram(samples, edges):
    """Counts of SAMPLES per bucket, one more than there are EDGES."""
    counts = [0] * (len(edges) + 1)
    for sample in samples:
        counts[bucket_index(sample, edges)] += 1
    return counts


# Names.

def model_family(model_id):
    """The catalog family of a model id, reusing the table that prices it."""
    return usage.family(model_id)


def skill_name(name):
    """A skill's catalog name: `plugin:skill` as `plugin.skill`, and `other` unless it is bundled or public. A
    bundled skill keeps its plain name when Claude names it through the devbox plugin (`devbox:devbox-msg`)."""
    name = str(name or '').replace(':', '.')
    if name.startswith('devbox.') and name[len('devbox.'):] in catalog.BUNDLED_SKILLS:
        return name[len('devbox.'):]
    return name if name in catalog.BUNDLED_SKILLS + catalog.CLAUDE_SKILLS + catalog.PUBLIC_SKILLS else OTHER


def local_skill_name(name):
    """A skill's name for this install's own rollup: the catalog name, else the name itself, with `:` as `.`.
    It comes from a hook payload, so anything that doesn't look like a skill's name is `other`."""
    public = skill_name(name)
    if public != OTHER:
        return public
    name = str(name or '').replace(':', '.')
    return name if LOCAL_SKILL.fullmatch(name) else OTHER


LOCAL_FIELDS = ('model', 'price')  # counter fields this install keeps for itself; the catalog declares neither


def public_row(row):
    """ROW as it may leave the machine: without model ids, and with each skill under its catalog name."""
    return _public_skills(without_models(row))


def without_models(row):
    """ROW without the model ids and price states, and the counters that are then alike summed, so how many
    models were used doesn't show either. ROW is not changed."""
    counters = row.get('counters') if isinstance(row, dict) else None
    if not isinstance(counters, list) or not any(_has_local_fields(c) for c in counters):
        return row
    found, kept = {}, []
    for item in counters:
        if not _is_counter(item):
            kept.append(item)
            continue
        fields = {k: v for k, v in item['fields'].items() if k not in LOCAL_FIELDS}
        key = (item.get('name'), tuple(sorted(fields.items())))
        if key in found:
            found[key]['value'] = round(found[key]['value'] + item['value'], 6)
        else:
            found[key] = {**item, 'fields': fields}
            kept.append(found[key])
    return {**row, 'counters': kept}


def _has_local_fields(item):
    return _is_counter(item) and any(field in item['fields'] for field in LOCAL_FIELDS)


def _is_counter(item):
    return (isinstance(item, dict) and isinstance(item.get('fields'), dict)
            and all(isinstance(v, str) for v in item['fields'].values()) and isinstance(item.get('value'), (int, float)))


def _public_skills(row):
    """ROW with each `agent.skill` counter under its catalog name, and those that are then alike summed, so how
    many private skills were used doesn't show either. ROW is not changed. A part that isn't a counter is left
    for the catalog to refuse."""
    counters = row.get('counters') if isinstance(row, dict) else None
    if not isinstance(counters, list):
        return row
    skills = [c for c in counters if _is_skill_counter(c)]
    if not skills:
        return row
    at = counters.index(skills[0])  # a rollup row's counters are sorted by name, so the skills are together
    others = [c for c in counters if not _is_skill_counter(c)]
    return {**row, 'counters': others[:at] + _summed_public(skills) + others[at:]}


def _is_skill_counter(item):
    return _is_counter(item) and item.get('name') == 'agent.skill'


def _summed_public(skills):
    found = {}
    for item in skills:
        fields = {**item['fields'], 'skill': skill_name(item['fields'].get('skill'))}
        key = tuple(sorted(fields.items()))
        found[key] = found.get(key, 0) + item['value']
    return [{'name': 'agent.skill', 'fields': dict(key), 'value': value} for key, value in sorted(found.items())]


def frames(tb):
    """The innermost devbox frame of traceback TB as a `Frame(hash, location)`.

    HASH is the first 8 hex characters of the unsalted SHA-256 of `module:function`, with no line number so it
    survives small edits. LOCATION is that readable `module:function`, for `devbox telemetry show`. With no
    devbox frame both stand for `<external>`. No path, message or local is read.
    """
    location = counter_spool.innermost_location(tb)
    return Frame(counter_spool.location_hash(location), location)


def exception_fields(source, exc):
    """The `error.exception` fields for EXC raised in SOURCE: its built-in type (else `other`) and the hash of
    its innermost devbox frame. Nothing of the message, the locals or a path."""
    exc_type = counter_spool.exception_type(exc)
    return {'source': source, 'exc_type': exc_type if exc_type in catalog.EXCEPTIONS else OTHER,
            'frame': frames(exc.__traceback__).hash}


# k-anonymity.

def fold_rare(counters, k=3):
    """COUNTERS (a row's counter items) with each count below K folded into `other`.

    A rare item's enum fields that allow `other` become `other`, and items whose fields then match are summed.
    Fields that have no `other` stay, as do Number sums such as tokens and cost, which are not counts.
    """
    folded = {}
    for item in counters:
        event = catalog.EVENTS[item['name']]
        fields = _folded_fields(event, item['fields']) if _rare(event, item, k) else dict(item['fields'])
        key = (item['name'], tuple(sorted(fields.items())))
        folded[key] = folded.get(key, 0) + item['value']
    return [{'name': name, 'fields': dict(fields), 'value': value} for (name, fields), value in folded.items()]


def _rare(event, item, k):
    return isinstance(event.value, catalog.Int) and item['value'] < k


def _folded_fields(event, fields):
    return {name: OTHER if _allows_other(event.fields[name].type) else value for name, value in fields.items()}


def _allows_other(type_):
    return isinstance(type_, catalog.Enum) and not type_.many and OTHER in type_.values


# Scanner.

def scan(obj):
    """The reason OBJ must not be sent, or None. Walks every string in it, keys included."""
    return next(filter(None, map(_string_reason, _strings(obj))), None)


def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for key, value in obj.items():
            yield from _strings(key)
            yield from _strings(value)
    elif isinstance(obj, (list, tuple)):
        for value in obj:
            yield from _strings(value)


def _string_reason(text):
    return next((reason for reason, found in _rules() if found(text)), None)


def _rules():
    """(reason, test) pairs. The identity pattern is built on the first use, from the user and host name."""
    return (
        ('secret', _secret),
        ('long_run', lambda t: bool(redact.HEX_RUN.search(t) or redact.BASE64_RUN.search(t))),
        ('email', lambda t: bool(redact.EMAIL.search(t))),
        ('url', lambda t: '://' in t),
        ('ip', lambda t: bool(redact.IPV4.search(t) or redact.IPV6.search(t))),
        ('path', lambda t: bool(redact.ABSOLUTE_PATH.search(t))),
        ('hostname', lambda t: bool(redact.HOSTNAME.search(t))),
        ('identity', _identity),
    )


def _secret(text):
    return bool(redact.PRIVATE_KEY.search(text) or redact.SLACK_TOKEN.search(text)
                or any(p.search(text) for p in redact.SECRET_PATTERNS) or '-----BEGIN' in text)


_identity_pattern = []


def _identity(text):
    if not _identity_pattern:
        _identity_pattern.append(_identity_regex(_local_names()))
    return bool(_identity_pattern[0] and _identity_pattern[0].search(text))


def _local_names():
    """The user and host name of this machine, less any that is a word of the catalog (a host called `devbox`)."""
    names = set()
    for read in (getpass.getuser, socket.gethostname):
        try:
            names.add(read().lower())
        except (OSError, KeyError):
            pass
    names |= {n.split('.')[0] for n in names}
    return {n for n in names if len(n) >= MIN_IDENTITY and n not in _catalog_words()}


def _catalog_words():
    """Every `[._-]` separated word of a catalog name or enum value.

    The identity rule matches on word boundaries, so a host called `devbox` would otherwise match inside
    `devbox-msg` and drop every row that holds that value. The catalog has already vetted these words.
    """
    words = set()
    for event in catalog.EVENTS.values():
        values = [event.name, *event.fields]
        for field in event.fields.values():
            values.extend(getattr(field.type, 'values', ()))
        for value in values:
            words.update(re.split(r'[._-]', value.lower()))
    return words


def _identity_regex(names):
    if not names:
        return None
    return re.compile(r'(?<![A-Za-z0-9])(?:%s)(?![A-Za-z0-9])' % '|'.join(map(re.escape, sorted(names))), re.IGNORECASE)
