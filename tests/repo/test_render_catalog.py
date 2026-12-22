import importlib.util
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    'render_catalog', Path(__file__).resolve().parents[2] / 'scripts/render_catalog.py')
render_catalog = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(render_catalog)


def test_catalog_html_has_the_import_map_in_place_of_the_marker():
    text = render_catalog.catalog_html()
    assert render_catalog.IMPORT_MAP_MARKER not in text
    assert '<script type="importmap">' in text


def test_every_theme_and_screen_has_its_own_file_name():
    names = {render_catalog.shot_name(t, s) for t in render_catalog.THEMES for s in render_catalog.SCREENS}
    assert len(names) == 10


def test_summary_lists_problems():
    text = render_catalog.summary(Path('out'), ['catalog-dark-phone.png: console: boom'])
    assert 'catalog-hc-desktop.png' in text and 'console: boom' in text
