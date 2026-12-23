"""Themes: the built-in manifest (web/ui/theme/themes/themes.json) and the user themes dropped into
$DEVBOX_STATE_DIR/themes/ (a themes.json of the same shape, one <id>.css per theme, fonts under fonts/).

A theme is custom properties and nothing else, so a user theme is checked before the gateway serves it:
only known token names, no remote URLs, fonts only from its own fonts/ folder. A theme that fails is
skipped with a log line, never an error. Plain stdlib, since the settings registry that reads the ids is
also in the helper bundle (Python 3.10, no web/ folder: the ids are then unknown and any value passes).
"""
import hashlib
import json
import logging
import re
from pathlib import Path

from devbox.paths import APP_ROOT
from devbox.store import devbox_store

log = logging.getLogger('devbox.themes')

THEME_DIR = APP_ROOT / 'web/ui/theme'
FONT_URL = '/static/user-themes/fonts/'
FONT_SUFFIXES = ('.woff2', '.woff', '.ttf', '.otf')
FONT_LIMIT = 2 * 1024 * 1024
CSS_LIMIT = 256 * 1024
MODES = ('light', 'dark')
LEGACY = ('system', 'light', 'dark')  # stored before theme modes; read as Graphite

_ID = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')
_COMMENT = re.compile(r'/\*.*?\*/', re.S)
_RULE = re.compile(r'([^{}]+)\{([^{}]*)\}')
_NAME = re.compile(r'--[\w-]+')
_FACE_PROPS = {'font-family', 'font-style', 'font-weight', 'font-display', 'font-stretch', 'unicode-range', 'src'}
_FACE_SRC = re.compile(r'url\(\s*"fonts/([\w.-]+)"\s*\)(?:\s*format\(\s*"[\w-]+"\s*\))?')
_FORBIDDEN = re.compile(r'url\(|@|expression|\\|javascript:|[<>]', re.I)

_cache = {}


def _read_json(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def builtin():
    """The built-in manifest's entries, or [] where there is no web/ folder."""
    data = _read_json(THEME_DIR / 'themes/themes.json')
    return [{**t, 'custom': False} for t in data['themes']] if isinstance(data, dict) and isinstance(data.get('themes'), list) else []


def known_tokens():
    """Every custom property tokens.css declares: the names a theme may set."""
    try:
        text = _COMMENT.sub('', (THEME_DIR / 'tokens.css').read_text())
    except OSError:
        return set()
    return set(re.findall(r'(--[\w-]+)\s*:', text))


def user_dir():
    return Path(devbox_store.state_dir()) / 'themes'


def _stamp(*paths):
    out = []
    for path in paths:
        try:
            info = path.stat()
            out.append((str(path), info.st_mtime_ns, info.st_size))
        except OSError:
            out.append((str(path), None, None))
    return tuple(out)


def _problem_font(name, fonts):
    path = fonts / name
    if path.suffix.lower() not in FONT_SUFFIXES or not path.is_file():
        return f'font file fonts/{name} is missing or not one of {", ".join(FONT_SUFFIXES)}'
    if path.stat().st_size > FONT_LIMIT:
        return f'font file fonts/{name} is over {FONT_LIMIT // 1024 // 1024} MB'
    return None


def _face_problem(body, fonts):
    """Why this @font-face is not allowed, or None."""
    for prop, value in _declarations(body):
        if prop not in _FACE_PROPS:
            return f'@font-face sets {prop}'
        if prop == 'src':
            urls = [u.strip() for u in value.split(',')]
            for url in urls:
                match = _FACE_SRC.fullmatch(url)
                if not match or '..' in match[1]:
                    return 'src must be url("fonts/<file>"), a file in the theme folder'
                if problem := _problem_font(match[1], fonts):
                    return problem
        elif _FORBIDDEN.search(value):
            return f'{prop} has a value that is not allowed'
    return None


def _declarations(body):
    pairs = []
    for part in body.split(';'):
        if part.strip():
            name, _, value = part.partition(':')
            name = name.strip()
            pairs.append((name if name.startswith('--') else name.lower(), value.strip()))
    return pairs


def css_problem(css, theme_id, tokens, fonts):
    """Why CSS is not a valid theme file for THEME_ID, or None. Only the theme's own :root rules and
    @font-face blocks, setting only known tokens (and color-scheme)."""
    if len(css) > CSS_LIMIT:
        return 'file is over 256 KB'
    text = _COMMENT.sub('', css)
    rules = list(_RULE.finditer(text))
    if _RULE.sub('', text).strip():
        return 'only plain rules are allowed (no @import, nesting or stray text)'
    own = {f':root[data-theme="{theme_id}"]', *(f':root[data-theme="{theme_id}"][data-mode="{m}"]' for m in MODES)}
    for rule in rules:
        selector, body = ' '.join(rule[1].split()), rule[2]
        if selector == '@font-face':
            if problem := _face_problem(body, fonts):
                return problem
        elif selector not in own:
            return f'selector {selector!r} is not the theme\'s own :root[data-theme="{theme_id}"] rule'
        else:
            for prop, value in _declarations(body):
                if prop != 'color-scheme' and not (_NAME.fullmatch(prop) and prop in tokens):
                    return f'{prop!r} is not a known token'
                if _FORBIDDEN.search(value):
                    return f'{prop} has a value that is not allowed (no URLs)'
    return None


def entry_problem(entry, taken):
    """Why a user manifest entry is not usable, or None."""
    if not isinstance(entry, dict):
        return 'not an object'
    theme_id, label, modes = entry.get('id'), entry.get('label'), entry.get('modes')
    if not isinstance(theme_id, str) or not _ID.fullmatch(theme_id):
        return 'id must be lowercase letters, digits and dashes'
    if theme_id in taken or theme_id in LEGACY:
        return f'id {theme_id} is already taken'
    if not isinstance(label, str) or not label.strip() or len(label) > 40:
        return 'label must be 1 to 40 characters'
    if not (isinstance(modes, list) and modes and len(set(modes)) == len(modes) and set(modes) <= set(MODES)):
        return 'modes must be ["light"], ["dark"] or both'
    if entry.get('font') is not None and not isinstance(entry['font'], str):
        return 'font must be a font family name'
    return None


def _load_custom(root):
    manifest = _read_json(root / 'themes.json')
    entries = manifest.get('themes') if isinstance(manifest, dict) else None
    if not isinstance(entries, list):
        return []
    tokens, taken, found = known_tokens(), {t['id'] for t in builtin()}, []
    if not tokens:
        log.warning('user themes skipped: tokens.css is unreadable, so they cannot be checked')
        return []
    for entry in entries:
        problem = entry_problem(entry, taken)
        css = None
        if not problem:
            name = entry.get('file') or entry['id'] + '.css'
            path = (root / name).resolve()
            if '/' in name or '\\' in name or path.parent != root.resolve() or path.suffix != '.css' or not path.is_file():
                problem = f'file {name} must be a .css file in the themes folder'
            else:
                try:
                    css = path.read_text()
                except (OSError, UnicodeDecodeError):
                    problem = f'file {name} is not readable text'
        if not problem:
            problem = css_problem(css, entry['id'], tokens, root / 'fonts')
        if problem:
            log.warning('user theme %s skipped: %s', entry.get('id') if isinstance(entry, dict) else entry, problem)
            continue
        taken.add(entry['id'])
        found.append(({'id': entry['id'], 'label': entry['label'].strip(), 'modes': entry['modes'],
                       **({'font': entry['font']} if entry.get('font') else {}), 'custom': True}, css))
    return found


def _listed_files(root):
    """The css files the user manifest names, for the cache stamp."""
    manifest = _read_json(root / 'themes.json')
    entries = manifest.get('themes') if isinstance(manifest, dict) else None
    if not isinstance(entries, list):
        return []
    return [root / str(t.get('file') or str(t.get('id')) + '.css') for t in entries if isinstance(t, dict)]


def custom():
    """[(entry, css)] of the valid user themes, re-read when the folder's files change."""
    root = user_dir()
    stamp = _stamp(root / 'themes.json', root / 'fonts', *_listed_files(root))
    hit = _cache.get(root)
    if hit and hit[0] == stamp:
        return hit[1]
    found = _load_custom(root)
    _cache[root] = (stamp, found)
    return found


def catalog():
    """Every theme the page offers, built-in first: what window.devboxThemes carries."""
    return builtin() + [entry for entry, _ in custom()]


def ids():
    """The theme ids a setting may name, or None where the manifest is not on disk (a remote helper)."""
    built = builtin()
    return [t['id'] for t in catalog()] if built else None


def _theme_css(theme):
    path = THEME_DIR / 'themes' / theme['file']
    return f'/* {theme["id"]} */\n' + path.read_text()


def bundle():
    """(css, etag): the built-in theme files then the user ones, in manifest order, as one stylesheet.
    A user theme's relative font urls point at the gateway's /static/user-themes/fonts/."""
    parts = [_theme_css(t) for t in builtin() if t.get('file')]
    parts += [f'/* custom: {entry["id"]} */\n' + _FACE_REWRITE.sub(lambda m: f'url("{FONT_URL}{m[1]}")', css)
              for entry, css in custom()]
    text = '\n'.join(parts)
    return text, hashlib.sha1(text.encode()).hexdigest()[:16]


_FACE_REWRITE = re.compile(r'url\(\s*"fonts/([\w.-]+)"\s*\)')


def font_file(name):
    """The user font file NAME, or None: a plain file name with an allowed suffix inside fonts/."""
    if not re.fullmatch(r'[\w.-]+', name) or name.startswith('.') or Path(name).suffix.lower() not in FONT_SUFFIXES:
        return None
    path = user_dir() / 'fonts' / name
    return path if path.is_file() and path.stat().st_size <= FONT_LIMIT else None
