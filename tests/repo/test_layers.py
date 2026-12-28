"""The packages in app/devbox form layers (docs/design/architecture.md): each imports only those below it."""
import ast
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2] / 'app' / 'devbox'
# Top to bottom.
LAYERS = ('cli', 'gateway', 'remote', 'runtime', 'install', 'ci', 'messaging', 'widgets', 'secrets', 'agents', 'store')
# The modules directly in devbox/, below every package.
SHARED = frozenset(path.stem for path in PACKAGE.glob('*.py')) - {'__init__'}


def test_every_package_has_a_layer():
    assert {path.parent.name for path in PACKAGE.glob('*/__init__.py')} == set(LAYERS)


def test_no_package_imports_one_above_it():
    upward = [f'{path}: {name}' for path, layer, name in _imports()
              if layer is not None and name not in SHARED and LAYERS.index(name) < LAYERS.index(layer)]
    assert upward == []


def test_shared_modules_import_no_package():
    assert [f'{path}: {name}' for path, layer, name in _imports() if layer is None and name not in SHARED] == []


def _imports():
    """(file, its package or None, the devbox package or shared module it imports), imports inside functions included."""
    for path in sorted(PACKAGE.rglob('*.py')):
        parts = path.relative_to(PACKAGE).parts
        layer = parts[0] if len(parts) > 1 else None
        for node in ast.walk(ast.parse(path.read_text())):
            for name in _devbox_names(node):
                yield path.relative_to(PACKAGE).as_posix(), layer, name


def _devbox_names(node):
    """What an import statement takes from directly under devbox."""
    if isinstance(node, ast.Import):
        modules = [alias.name for alias in node.names]
    elif isinstance(node, ast.ImportFrom) and node.module == 'devbox':
        modules = [f'devbox.{alias.name}' for alias in node.names]
    elif isinstance(node, ast.ImportFrom) and node.module:
        modules = [node.module]
    else:
        return []
    return [module.split('.')[1] for module in modules if module.startswith('devbox.')]
