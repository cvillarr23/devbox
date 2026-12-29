import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.store import stylesheet


def _entry(folder):
    (folder / 'parts').mkdir()
    (folder / 'parts/a.css').write_text('.a {}\n')
    (folder / 'parts/b.css').write_text('.b {}\n')
    (folder / 'base.css').write_text('/* entry */\n@import url("parts/b.css");\n@import url("parts/a.css");\n')
    return folder / 'base.css'


def test_the_parts_are_joined_in_import_order(tmp_path):
    assert stylesheet.bundle(_entry(tmp_path))[0] == '.b {}\n\n.a {}\n'


def test_unchanged_files_are_not_read_again(tmp_path, monkeypatch):
    entry = _entry(tmp_path)
    first = stylesheet.bundle(entry)
    monkeypatch.setattr(Path, 'read_text', lambda *a, **k: (_ for _ in ()).throw(AssertionError('read again')))
    assert stylesheet.bundle(entry) == first


def test_a_changed_part_is_served_with_a_new_etag(tmp_path):
    entry = _entry(tmp_path)
    first = stylesheet.bundle(entry)
    (tmp_path / 'parts/a.css').write_text('.a { color: red; }\n')
    text, etag = stylesheet.bundle(entry)
    assert 'color: red' in text and etag != first[1]
