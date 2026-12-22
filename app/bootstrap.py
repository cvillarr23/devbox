#!/usr/bin/env python3
"""Launcher for devbox.install.bootstrap. Users undo bootstrap on a target with `python3 ~/.local/share/devbox/bootstrap.py --remove`, so this path stays put."""
import runpy

if __name__ == '__main__':
    runpy.run_module('devbox.install.bootstrap', run_name='__main__', alter_sys=True)
