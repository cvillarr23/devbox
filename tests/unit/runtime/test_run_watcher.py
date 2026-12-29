"""The read-only client that a view-only terminal runs."""
import os
import signal

from devbox.runtime import spawn


def test_zellij_marks_its_drawings_for_the_watcher(monkeypatch):
    started = []

    class Child:
        def __init__(self, argv, env=None):
            started.append((argv, env))

        def wait(self):
            return 0

    monkeypatch.setattr(spawn.subprocess, 'Popen', Child)
    monkeypatch.setattr(signal, 'signal', lambda *_: None)
    assert spawn.run_watcher('one') == 0
    [(argv, env)] = started
    assert argv[-2:] == ['watch', 'one']
    assert env == {**os.environ, 'TERM': 'alacritty'}  # what makes Zellij send the markers
