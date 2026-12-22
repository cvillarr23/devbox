#!/usr/bin/env python3
"""Launcher for devbox.remote.remote. The gateway runs ~/.local/share/devbox/remote.py on every SSH target, so this path stays put."""
import runpy

if __name__ == '__main__':
    runpy.run_module('devbox.remote.remote', run_name='__main__', alter_sys=True)
