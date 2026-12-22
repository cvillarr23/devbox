#!/usr/bin/env python3
"""Launcher for devbox.install.bootstrap. Users undo bootstrap on a target with `python3 ~/.local/share/devbox/bootstrap.py --remove`, so this path stays put."""
import runpy
import sys
from pathlib import Path

# PYTHONSAFEPATH (or -P) leaves the script's directory off sys.path, and the package lives beside this file.
sys.path.insert(0, str(Path(__file__).resolve().parent))

if __name__ == '__main__':
    runpy.run_module('devbox.install.bootstrap', run_name='__main__', alter_sys=True)
else:
    # A helper process started before an upgrade keeps its old code, which still imports this file by
    # its old name (cli.py: remote.queue_request, diagnostics.py: bootstrap.managed_link).
    import importlib

    # Every attribute, private ones too: the old spawn.py calls bootstrap._backup_once and _write_atomic.
    globals().update({k: v for k, v in vars(importlib.import_module('devbox.install.bootstrap')).items() if not k.startswith('__')})
