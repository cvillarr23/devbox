"""What the pacer of a watcher's output holds back, and what it drops."""
import pytest

from devbox.gateway import watch_pacer
from devbox.gateway.watch_pacer import BEGIN, END


class Clock:
    now = 100.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def pacer(clock):
    return watch_pacer.WatchPacer(clock)


def rows(*texts, first=1):
    return b''.join(b'\x1b[%d;1H\x1b[m%s' % (row, text) for row, text in enumerate(texts, first))


def drawing(body):
    return BEGIN + body + END


def test_a_drawing_of_every_row_replaces_the_held_one(pacer):
    pacer.feed(drawing(rows(b'a', b'b')) + drawing(rows(b'c', b'd')))
    assert pacer.take() == rows(b'c', b'd')


def test_drawings_of_other_rows_are_kept_in_order(pacer):
    first, second, third = rows(b'a', b'b'), rows(b'c'), rows(b'd', first=2)
    pacer.feed(drawing(first) + drawing(second) + drawing(third))
    assert pacer.take() == first + second + third


def test_a_row_written_from_its_middle_does_not_replace_it(pacer):
    first, second = rows(b'abc'), b'\x1b[1;2Hx'
    pacer.feed(drawing(first) + drawing(second))
    assert pacer.take() == first + second


def test_a_cursor_left_on_a_row_does_not_count_as_writing_it(pacer):
    first, second = rows(b'a', b'b'), rows(b'c') + b'\x1b[2;1H\x1b[m\x1b[?25h'
    pacer.feed(drawing(first) + drawing(second))
    assert pacer.take() == first + second


def test_an_erased_row_is_written(pacer):
    second = b'\x1b[1;1H\x1b[m\x1b[K'
    pacer.feed(drawing(rows(b'a')) + drawing(second))
    assert pacer.take() == second


def test_output_between_drawings_is_never_dropped(pacer):
    pacer.feed(b'setup' + drawing(rows(b'a')) + b'\x1b[c' + drawing(rows(b'b')))
    assert pacer.take() == b'setup\x1b[c' + rows(b'b')


@pytest.mark.parametrize('cut', range(1, len(drawing(rows(b'a')))))
def test_a_drawing_split_anywhere_is_put_together(pacer, cut):
    whole = drawing(rows(b'a'))
    pacer.feed(whole[:cut])
    early = pacer.take()
    pacer.feed(whole[cut:])
    assert early + pacer.take() == rows(b'a')


def test_output_without_markers_passes_as_it_comes(pacer):
    pacer.feed(rows(b'a'))
    assert pacer.delay() == 0 and pacer.take() == rows(b'a')
    pacer.feed(rows(b'b'))
    assert pacer.delay() == 0


def test_a_drawing_waits_a_second_after_the_last_one(pacer, clock):
    assert pacer.delay() is None
    pacer.feed(drawing(rows(b'a')))
    assert pacer.delay() == 0
    pacer.take()
    clock.now += 0.25
    pacer.feed(drawing(rows(b'b')))
    assert pacer.delay() == watch_pacer.INTERVAL - 0.25
    pacer.hurry()
    assert pacer.delay() == 0


def test_held_output_is_bounded(pacer, monkeypatch):
    monkeypatch.setattr(watch_pacer, 'MAX_HELD', 100)
    pacer.feed(drawing(rows(b'a')))
    pacer.take()
    pacer.feed(drawing(rows(b'x' * 200)))
    assert pacer.delay() == 0
    pacer.take()
    pacer.feed(BEGIN + b'y' * 200)  # no end in sight
    assert pacer.delay() == 0 and pacer.take() == b'y' * 200


def test_an_unfinished_drawing_is_given_up_at_the_end(pacer):
    pacer.feed(BEGIN + rows(b'a'))
    assert pacer.drain() == rows(b'a')


def test_a_held_screen_is_never_replaced_by_part_of_one(pacer):
    screen = rows(b'a', b'b', b'c')
    parts = [rows(b'd'), rows(b'e', b'f'), rows(b'g', first=3), b'\x1b[2;4Hh']
    pacer.feed(b''.join(map(drawing, [screen, *parts])))
    assert pacer.take().startswith(screen)
    pacer.feed(b''.join(map(drawing, [screen, *parts, rows(b'x', b'y', b'z')])))
    assert pacer.take() == rows(b'x', b'y', b'z')
