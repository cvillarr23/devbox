import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.store import settings_registry, themes

OWN = '@font-face{font-family:"Aa";src:url("fonts/aa.woff2") format("woff2")}\n'
CSS = ':root[data-theme="sunset"]{--bg:#fff;--fg:#111;--font-sans:"Aa",sans-serif;color-scheme:light}'


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """A temp state dir with a themes/ folder; the real config and state are never touched."""
    monkeypatch.setenv('DEVBOX_STATE_DIR', str(tmp_path))
    monkeypatch.setenv('DEVBOX_CONFIG', str(tmp_path / 'config.toml'))
    (tmp_path / 'themes/fonts').mkdir(parents=True)
    return tmp_path / 'themes'


def add(folder, css=CSS, **entry):
    entry = {'id': 'sunset', 'label': 'Sunset', 'modes': ['light'], **entry}
    path = folder / 'themes.json'
    data = json.loads(path.read_text()) if path.exists() else {'themes': []}
    data['themes'].append(entry)
    path.write_text(json.dumps(data))
    target = folder / (entry.get('file') or entry['id'] + '.css')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(css)


def ids():
    return [t['id'] for t in themes.catalog()]


def test_the_built_in_manifest_lists_every_theme_file():
    assert [t['id'] for t in themes.builtin()] == ['graphite', 'grove', 'hc']
    for theme in themes.builtin():
        assert theme.get('file') is None or (themes.THEME_DIR / 'themes' / theme['file']).is_file()
    assert themes.builtin()[0]['contrastFallback'] == 'hc'


def test_a_valid_user_theme_is_listed_tagged_custom_and_in_the_bundle(folder):
    (folder / 'fonts/aa.woff2').write_bytes(b'font')
    add(folder, OWN + CSS, font='Aa')
    sunset = themes.catalog()[-1]
    assert sunset == {'id': 'sunset', 'label': 'Sunset', 'modes': ['light'], 'font': 'Aa', 'custom': True}
    css, _ = themes.bundle()
    assert ':root[data-theme="sunset"]' in css and ':root[data-theme="grove"]' in css
    assert 'url("/static/user-themes/fonts/aa.woff2")' in css and 'url("fonts/' not in css


def test_the_bundle_changes_when_a_theme_is_dropped_in_or_edited(folder):
    first = themes.bundle()[1]
    add(folder)
    second = themes.bundle()[1]
    (folder / 'sunset.css').write_text(CSS.replace('#fff', '#eeeeee'))
    assert len({first, second, themes.bundle()[1]}) == 3


@pytest.mark.parametrize('css', [
    ':root[data-theme="sunset"]{--not-a-token:red}',
    ':root[data-theme="sunset"]{--bg:url(https://evil.test/x.png)}',
    ':root[data-theme="sunset"]{background:red}',
    ':root[data-theme="other"]{--bg:red}',
    ':root{--bg:red}',
    '@import url("https://evil.test/a.css");',
    ':root[data-theme="sunset"]{--bg:red} body{display:none}',
    '@font-face{font-family:"X";src:url("https://evil.test/f.woff2")}',
    '@font-face{font-family:"X";src:url("fonts/../../secret.woff2")}',
    '@font-face{font-family:"X";src:url("fonts/missing.woff2")}',
    '@font-face{font-family:"X";src:url("data:font/woff2;base64,AAAA")}',
])
def test_an_unsafe_theme_is_skipped_and_the_others_still_load(folder, css):
    add(folder, css)
    assert ids() == ['graphite', 'grove', 'hc']


@pytest.mark.parametrize('entry', [
    {'id': 'Bad Id'}, {'id': 'grove'}, {'id': 'light'}, {'modes': []}, {'modes': ['sepia']}, {'label': ''},
    {'file': '../escape.css'}, {'file': 'sub/dir.css'}, {'file': 'sunset.txt'},
])
def test_a_bad_manifest_entry_is_skipped(folder, entry):
    (folder / 'escape.css').write_text(CSS)
    add(folder, **entry)
    assert ids() == ['graphite', 'grove', 'hc']


def test_a_font_over_the_limit_is_refused(folder, monkeypatch):
    monkeypatch.setattr(themes, 'FONT_LIMIT', 3)
    (folder / 'fonts/aa.woff2').write_bytes(b'toolarge')
    add(folder, OWN + CSS)
    assert 'sunset' not in ids()
    assert themes.font_file('aa.woff2') is None


def test_font_files_are_served_only_by_plain_name_and_allowed_suffix(folder):
    (folder / 'fonts/aa.woff2').write_bytes(b'x')
    (folder / 'fonts/notes.txt').write_text('x')
    assert themes.font_file('aa.woff2') == folder / 'fonts/aa.woff2'
    for name in ('notes.txt', '../themes.json', '..%2Fx.woff2', '.hidden.woff2', 'missing.woff2'):
        assert themes.font_file(name) is None


def test_a_broken_or_missing_manifest_adds_nothing(folder):
    assert ids() == ['graphite', 'grove', 'hc']
    (folder / 'themes.json').write_text('{nope')
    assert ids() == ['graphite', 'grove', 'hc']


def test_the_appearance_setting_accepts_a_dropped_in_theme_and_the_old_values(folder):
    key = 'appearance.theme'
    for value in ('grove', 'hc', 'system', 'light', 'dark'):
        assert settings_registry.coerce(settings_registry.BY_KEY[key], value) == value
    with pytest.raises(ValueError):
        settings_registry.coerce(settings_registry.BY_KEY[key], 'sunset')
    add(folder)
    assert settings_registry.coerce(settings_registry.BY_KEY[key], 'sunset') == 'sunset'
    choices = {s['key']: s for sec in settings_registry.describe() for s in sec['settings']}[key]['choices']
    assert choices[:4] == ['graphite', 'grove', 'hc', 'sunset']


def test_without_a_web_folder_the_theme_setting_accepts_any_value(monkeypatch, tmp_path):
    monkeypatch.setattr(themes, 'THEME_DIR', tmp_path)
    assert themes.ids() is None
    assert settings_registry.coerce(settings_registry.BY_KEY['appearance.theme'], 'anything') == 'anything'


def test_user_themes_are_skipped_when_the_token_list_cannot_be_read(folder, monkeypatch, caplog):
    add(folder)
    assert 'sunset' in ids()
    monkeypatch.setattr(themes, 'THEME_DIR', folder)  # no tokens.css here, so nothing can be checked
    themes._cache.clear()
    with caplog.at_level('WARNING', logger='devbox.themes'):
        assert themes.custom() == []
    assert 'cannot be checked' in caplog.text
