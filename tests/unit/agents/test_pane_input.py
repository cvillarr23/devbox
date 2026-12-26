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


class Viewers:
    """Attached clients, each focused on its own pane, as Zellij 0.41.2 and 0.46.2 treat them.

    Zellij types through ACTING alone. focus-next-pane moves every client to one pane on 0.41.2 (FOLLOW),
    and only the acting client on 0.46.2.
    """
    PANES = ['0', '1', '2']

    def __init__(self, focus, acting, follow):
        self.focus, self.acting, self.follow = dict(enumerate(focus, 1)), acting, follow
        self.typed = []

    def action(self, session, *args):
        if args[0] == 'list-clients':
            return 'CLIENT_ID ZELLIJ_PANE_ID RUNNING_COMMAND\n' + ''.join(
                '%s         terminal_%s     sh\n' % row for row in self.focus.items())
        if args[0] == 'focus-next-pane':
            step = self.PANES[(self.PANES.index(self.focus[self.acting]) + 1) % len(self.PANES)]
            self.focus.update(dict.fromkeys(self.focus if self.follow else [self.acting], step))
        if args[0] == 'write-chars':
            self.typed.append((self.focus[self.acting], args[1]))
        return ''


@pytest.mark.parametrize('follow', [True, False], ids=['0.41.2', '0.46.2'])
@pytest.mark.parametrize('acting', [1, 2])
@pytest.mark.parametrize('focus', [['0', '0'], ['0', '2'], ['2', '0'], ['1', '2']])
def test_keys_reach_the_pane_when_viewers_look_at_different_ones(monkeypatch, focus, acting, follow):
    viewers = Viewers(focus, acting, follow)
    monkeypatch.setattr(pane_input, '_action', viewers.action)
    monkeypatch.setattr(pane_input.time, 'sleep', lambda seconds: None)
    assert pane_input.press('s', '0', ['hello', 'again'])
    assert viewers.typed == [('0', 'hello'), ('0', 'again')]


def test_keys_are_refused_when_no_client_can_reach_the_pane(monkeypatch):
    viewers = Viewers(['0', '1'], 1, False)
    monkeypatch.setattr(pane_input, '_action', viewers.action)
    monkeypatch.setattr(pane_input.time, 'sleep', lambda seconds: None)
    assert not pane_input.press('s', '7', ['hello'])
    assert viewers.typed == []


def test_a_plugin_pane_is_not_the_terminal_pane_with_its_number(monkeypatch):
    """Zellij numbers the two kinds separately, and its bars can take focus while they load."""
    listed = 'CLIENT_ID ZELLIJ_PANE_ID RUNNING_COMMAND\n1         plugin_0     zellij:tab-bar\n2         terminal_0     sh\n'
    monkeypatch.setattr(pane_input, '_action', lambda session, *args: listed)
    assert pane_input.focused_panes('s') == ['plugin_0', '0']
