#!/usr/bin/env python3
"""Launcher for devbox.install.native_install. scripts/install-macos.sh, including older copies, runs app/native_install.py from each release, so this path stays put."""
import runpy

if __name__ == '__main__':
    runpy.run_module('devbox.install.native_install', run_name='__main__', alter_sys=True)
