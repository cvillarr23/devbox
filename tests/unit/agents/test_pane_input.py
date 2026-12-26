"""Reading a pane works with each Zellij's own `dump-screen` syntax (pane_input)."""
import os

import pytest

from devbox.agents import pane_input

# Accepts only the form its version knows, as the real command line parser does.
FAKE_ZELLIJ = '''#!/bin/sh
[ "$1" = --version ] && { echo "%(version)s"; exit 0; }
shift 3  # -s SESSION action
case "$1" in
  list-clients) printf 'CLIENT_ID ZELLIJ_PANE_ID RUNNING_COMMAND\\n1         terminal_0     sh\\n' ;;
  dump-screen)
    if [ "%(form)s" = option ]; then
      [ "$2" = --path ] && [ $# = 3 ] || { echo "Found argument '$2' which wasn't expected" >&2; exit 2; }
      echo screen > "$3"
    else
      [ $# = 2 ] || { echo "Found argument '$2' which wasn't expected" >&2; exit 2; }
      echo screen > "$2"
    fi ;;
esac
'''


@pytest.mark.parametrize('version, form', [
    ('zellij 0.41.2', 'positional'),
    ('zellij 0.43.1', 'positional'),
    ('zellij 0.44.0', 'option'),
    ('zellij 0.46.2', 'option'),
    ('zellij 1.0.0', 'option'),
    ('zellij (custom build)', 'option'),
])
def test_dump_uses_the_syntax_of_the_installed_zellij(tmp_path, monkeypatch, version, form):
    fake = tmp_path / 'zellij'
    fake.write_text(FAKE_ZELLIJ % {'version': version, 'form': form})
    fake.chmod(0o755)
    monkeypatch.setenv('PATH', '%s:%s' % (tmp_path, os.environ['PATH']))
    assert pane_input.dump_screen('s', '0') == 'screen\n'
