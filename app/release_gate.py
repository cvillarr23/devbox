#!/usr/bin/env python3
"""Launcher for devbox.install.release_gate. The release-gate Jobs run `python -m release_gate` from app/ (deploy/kubernetes/components/release-gate), so this path stays put."""
import runpy
import sys
from pathlib import Path

# PYTHONSAFEPATH (or -P) leaves the script's directory off sys.path, and the package lives beside this file.
sys.path.insert(0, str(Path(__file__).resolve().parent))

if __name__ == '__main__':
    runpy.run_module('devbox.install.release_gate', run_name='__main__', alter_sys=True)
