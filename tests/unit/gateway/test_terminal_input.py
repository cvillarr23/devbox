"""Which terminal input counts as using the terminal."""
import pytest

from devbox.gateway.terminal_input import WAKE, sort_input


@pytest.mark.parametrize('data', [
    b'a', b'\r', b'\x1b', b'\x04', 'é'.encode(), b'\x1b[A', b'\x1bOA', b'\x1b[1;5C', b'\x1b[1;2R', b'\x1b[3~',
    b'\x1b[13;2u', b'\x1b[200~pasted\x1b[201~', b'\x1b[Z', b'\x1bb'])
def test_keys_are_typing(data):
    assert sort_input(data) == (data, False)


@pytest.mark.parametrize('data', [
    b'\x1b[I', b'\x1b[O', b'\x1b[?1;2c', b'\x1b[>0;276;0c', b'\x1b[24;80R', b'\x1b[0n', b'\x1b[?2026;2$y',
    b'\x1b[?1u', b'\x1b[?997;1n', b'\x1b[8;24;80t', b'\x1b]11;rgb:11/13/15\x07', b'\x1b]10;rgb:1/2/3\x1b\\',
    b'\x1bP1+r5463\x1b\\', b'\x1b[<35;10;5M', b'\x1b[<0;10;5m', b'\x1b[I\x1b[<35;1;1M'])
def test_reports_the_terminal_sends_by_itself_are_not(data):
    assert sort_input(data) == (b'', False)


@pytest.mark.parametrize('data', [b'\x1b[<0;10;5M', b'\x1b[<64;10;5M', b'\x1b[<65;1;1M', b'\x1b[M !!', WAKE])
def test_clicks_and_scrolls_are_use_but_not_typing(data):
    assert sort_input(data) == (b'', True)


def test_a_key_between_reports_is_kept():
    assert sort_input(b'\x1b[Iy\x1b[<0;1;1M') == (b'y', True)
