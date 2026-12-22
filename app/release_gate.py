#!/usr/bin/env python3
"""Launcher for devbox.install.release_gate. The release-gate Jobs run `python -m release_gate` from app/ (deploy/kubernetes/components/release-gate), so this path stays put."""
import runpy

if __name__ == '__main__':
    runpy.run_module('devbox.install.release_gate', run_name='__main__', alter_sys=True)
