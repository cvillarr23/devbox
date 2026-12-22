#!/usr/bin/env python3
"""Launcher for devbox.gateway.server. bin/entrypoint, the native install's launchd job and pgrep checks name app/server.py, so this path stays put."""
import runpy
import sys
from pathlib import Path

# PYTHONSAFEPATH (or -P) leaves the script's directory off sys.path, and the package lives beside this file.
sys.path.insert(0, str(Path(__file__).resolve().parent))

if __name__ == '__main__':
    runpy.run_module('devbox.gateway.server', run_name='__main__', alter_sys=True)
