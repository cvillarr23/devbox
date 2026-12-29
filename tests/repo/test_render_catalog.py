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


def test_shot_name_uses_group_state_theme_and_screen():
    name = render_catalog.shot_name('menu', 'open, with arrows', 'grove-dark', 'phone')
    assert name == 'catalog-menu--open-with-arrows--grove-dark--phone.png'


def test_slug_collisions_get_distinct_names_in_catalog_order():
    states = [
        render_catalog.CatalogState(0, 0, 'menu', 'Open'),
        render_catalog.CatalogState(0, 1, 'menu', 'open!'),
        render_catalog.CatalogState(0, 2, 'menu', 'closed'),
    ]
    names = [name for _, name in render_catalog.named_states(states, 'dark', 'desktop')]
    assert names == [
        'catalog-menu--open--dark--desktop.png',
        'catalog-menu--open--dark--desktop-2.png',
        'catalog-menu--closed--dark--desktop.png',
    ]


def test_summary_shows_counts_and_problems():
    text = render_catalog.summary(
        {('dark', 'phone'): 3, ('hc', 'desktop'): 2},
        ['catalog-menu--open--dark--phone.png: fixture: boom'],
    )
    assert '3 shots' in text and '2 shots' in text and '5 shots' in text
    assert 'catalog-menu--open--dark--phone.png: fixture: boom' in text


def test_shoot_css_hides_only_the_catalog_page_chrome():
    css = render_catalog.SHOOT_CSS
    assert '#catalog > .dx-topbar' in css
    assert '#catalog > .cat-controls' in css
    assert '\nbody.cat-shooting .dx-topbar' not in css
