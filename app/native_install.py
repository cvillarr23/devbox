#!/usr/bin/env python3
"""Launcher for devbox.install.native_install. scripts/install-macos.sh, including older copies, runs app/native_install.py from each release, so this path stays put."""
import runpy
import sys
from pathlib import Path

# PYTHONSAFEPATH (or -P) leaves the script's directory off sys.path, and the package lives beside this file.
sys.path.insert(0, str(Path(__file__).resolve().parent))

if __name__ == '__main__':
    runpy.run_module('devbox.install.native_install', run_name='__main__', alter_sys=True)
