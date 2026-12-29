"""What a terminal client's input is: typing, use of the mouse, or a report the terminal sends by itself.

A terminal sends input nobody typed: focus changes, mouse movement and answers to the program's questions.
Those must not count as using the terminal.
"""
import re

# What a page tells the gateway as input, in the private sequence of terminal_relay.py. Never for the terminal.
FROM_PAGE = b'\x1b]7075;'
WAKE = FROM_PAGE + b'wake\x07'    # a view-only terminal was tapped or scrolled
READY = FROM_PAGE + b'ready\x07'  # the page has the size of the mode it was told last
_AUTOMATIC = re.compile(
    rb'\x1b\[[IO]'                                # focus in and out
    rb'|\x1b\[[?>=][\d;:]*(?:\$y|[cnuRy])'        # device, mode, keyboard and colour-scheme answers
    rb'|\x1b\[[\d;]+(?:\$y|[cnt])'                # the same without a prefix, and window sizes
    rb'|\x1b\[(?!1;[2-8]R)\d+;\d+R'               # cursor position; 1;2R to 1;8R is F3 with a modifier
    rb'|\x1b[\]P_^][^\x07\x1b]*(?:\x07|\x1b\\)')  # colours and other string answers
_MOUSE = re.compile(rb'\x1b\[<(\d+);\d+;\d+([Mm])|\x1b\[M(.)..', re.DOTALL)
_MOVED = 32  # the bit of a mouse report's button that says the pointer moved


def _pressed(report):
    """Whether a mouse report is a press or a scroll, and not a movement or a release."""
    button, end, old_button = report.groups()
    if old_button is not None:
        return not (old_button[0] - 32) & _MOVED and (old_button[0] - 32) & 3 != 3
    return end == b'M' and not int(button) & _MOVED


def sort_input(data):
    """(keys, mouse): the typed bytes in DATA, and whether it holds a click, a tap or a scroll."""
    mouse = WAKE in data or any(_pressed(report) for report in _MOUSE.finditer(data))
    return _AUTOMATIC.sub(b'', _MOUSE.sub(b'', data)), mouse
