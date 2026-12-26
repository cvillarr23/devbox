#!/usr/bin/env bash
# Runs a throwaway gateway for testing the kit: its own HOME, state, Zellij sockets and ports, loopback only.
# usage: gateway.sh DIR [PORT]   (DIR is created; keep it short, since Unix socket paths are limited)
set -euo pipefail
dir=$1; port=${2:-17680}
repo=$(cd "$(dirname "$0")/../.." && pwd)
python=${PYTHON:-python3}
mkdir -p "$dir"/{home,state,z,work,tmp}
exec env -i PATH="$PATH" LANG=C.UTF-8 TERM=xterm-256color SHELL="${KIT_SHELL:-/bin/bash}" USER="${USER:-kit}" \
  HOME="$dir/home" TMPDIR="$dir/tmp" ZELLIJ_SOCKET_DIR="$dir/z" DEVBOX_STATE_DIR="$dir/state" DEVBOX_WORKSPACE="$dir/work" \
  DEVBOX_SOCKET="$dir/s.sock" DEVBOX_BIND_HOST=127.0.0.1 DEVBOX_PORT="$port" PYTHONPATH="$repo/app" \
  "$python" -m devbox.gateway.server
