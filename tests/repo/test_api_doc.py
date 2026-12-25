"""docs/api.md and the gateway's routes agree, both ways."""
import ast
import inspect
import re
from pathlib import Path

import pytest

from devbox.gateway import server
from devbox.runtime import runtime

DOC = Path(__file__).resolve().parents[2] / 'docs/api.md'
DOCUMENTED = re.compile(r'`(GET|POST|PUT|PATCH|DELETE) (/api/[^`?\s]*)(?:\?[^`]*)?`')
SESSION = '/api/sessions/{name}/'


@pytest.fixture
def routes(state):
    """(method, path template) for every /api/ route the router knows by itself."""
    app = server.create_app(runtime.Runtime())
    return {(route.method, route.resource.canonical) for route in app.router.routes()
            if route.resource.canonical.startswith('/api/') and route.method != 'HEAD'
            and route.resource.canonical != SESSION + '{action}'}


def documented():
    return set(DOCUMENTED.findall(DOC.read_text()))


def session_actions():
    """The actions behind the router's one catch-all: those `server.session` compares `action` with, and the
    operations it relays."""
    found = set()
    for node in ast.walk(ast.parse(inspect.getsource(server.session))):
        if isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id == 'action':
            found |= {c.value for c in ast.walk(node.comparators[0]) if isinstance(c, ast.Constant)}
        if isinstance(node, ast.Call) and getattr(node.func, 'attr', '') == 'startswith' \
                and getattr(node.func.value, 'id', '') == 'action':
            found.add(node.args[0].value + '{widget}')
    # `notes` is the document's own GET and PUT; the operation is relayed as notes-command.
    return found | (set(runtime.Runtime.OPERATIONS) - {'notes'}) | {'notes-command'}


def test_every_route_is_documented(routes):
    found = documented()
    paths = {path for _, path in found}
    missing = sorted('%s %s' % (method, path) for method, path in routes
                     if (path not in paths if method == '*' else (method, path) not in found))
    assert missing == []


def test_every_session_action_is_documented():
    actions = session_actions()
    assert {'reconnect', 'status/ack', 'forward', 'widgets/{widget}'} <= actions  # the collector still finds them
    paths = {path for _, path in documented()}
    assert sorted(a for a in actions if SESSION + a not in paths) == []


def test_every_documented_route_exists(routes):
    templates = {path for _, path in routes}
    actions = {SESSION + a for a in session_actions()}
    gone = sorted('%s %s' % (method, path) for method, path in documented()
                  if path not in actions and (method, path) not in routes and ('*', path) not in routes)
    assert gone == [], templates
