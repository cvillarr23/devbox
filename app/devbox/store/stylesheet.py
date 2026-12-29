"""A stylesheet kept as parts, joined for the browser into one response.

The entry file is nothing but `@import url("...");` lines, in cascade order, under a comment. A plain static
server follows them natively; the gateway serves the joined text, so a page makes one request. A part can't
use a relative url(): the browser would resolve it against the entry's folder here and the part's there."""
import hashlib
import re

_IMPORT = re.compile(r'^@import url\("([\w./-]+)"\);$', re.MULTILINE)
_cache = {}  # entry -> (stamp of its files, those files, (css, etag))


def joined(entry):
    """The files that ENTRY imports, in order, with a blank line between two of them."""
    return '\n'.join(part.read_text() for part in _parts(entry))


def bundle(entry):
    """(css, etag) for ENTRY's joined stylesheet, read again only when one of its files changes: the gateway
    asks on the event loop for every page load."""
    hit = _cache.get(entry)
    if hit and hit[0] == _stamp(hit[1]):
        return hit[2]
    return _read(entry)


def _parts(entry):
    return [entry.parent / name for name in _IMPORT.findall(entry.read_text())]


def _read(entry):
    files = [entry, *_parts(entry)]
    stamp = _stamp(files)  # before the text, so a write during the read is picked up by the next call
    text = joined(entry)
    built = text, hashlib.sha1(text.encode()).hexdigest()[:16]
    _cache[entry] = (stamp, files, built)
    return built


def _stamp(files):
    return [(stat.st_mtime_ns, stat.st_size) for stat in (path.stat() for path in files)]
