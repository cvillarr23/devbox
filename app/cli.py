#!/usr/bin/env python3
"""Launcher for devbox.cli.cli. bin/devbox and the other CLI wrappers (image, native install and the remote helper's bin/) run app/cli.py, so this path stays put."""
import runpy
import sys
from pathlib import Path

# PYTHONSAFEPATH (or -P) leaves the script's directory off sys.path, and the package lives beside this file.
sys.path.insert(0, str(Path(__file__).resolve().parent))

if __name__ == '__main__':
    runpy.run_module('devbox.cli.cli', run_name='__main__', alter_sys=True)
else:
    # A helper process started before an upgrade keeps its old code, which still imports this file by
    # its old name (mcp_server.py imports cli inside every tool).
    import importlib

    # Every attribute, private ones too, as the old flat module had them.
    globals().update({k: v for k, v in vars(importlib.import_module('devbox.cli.cli')).items() if not k.startswith('__')})
