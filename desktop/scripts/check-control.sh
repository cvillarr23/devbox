#!/usr/bin/env bash
# Proves the control socket with the built app: a script of the user can ask it, and another user can't.
# Run from desktop/, on Linux inside xvfb-run. It needs sudo, to be another user.
#
#   scripts/check-control.sh [APP]
#
# APP is the program, the debug build by default. The app gets a home of its own.
set -euo pipefail

program=$(realpath "${1:-target/debug/devbox-desktop}")

# A virtual display has no GPU.
export WEBKIT_DISABLE_COMPOSITING_MODE=1 WEBKIT_DISABLE_DMABUF_RENDERER=1

fail() {
  echo "$*" >&2
  exit 1
}

# Asks the socket at $1 for a method that the app doesn't have, which the command can't send.
send_unknown() {
  python3 - "$1" <<'PYTHON'
import socket, sys
with socket.socket(socket.AF_UNIX) as app:
    app.settimeout(10)
    app.connect(sys.argv[1])
    app.sendall(b'{"id": 1, "method": "prompt.answer"}\n')
    print(app.makefile().readline())
PYTHON
}

# Open to everybody, so that only the socket's own folder can keep another user out. The name is short,
# because a socket's path has room for about 100 bytes.
home=$(mktemp -d /tmp/dbx.XXXXXX)
mkdir -p "$home/run" "$home/Library/Application Support"
chmod -R 755 "$home"
cp "$program" "$home/devbox-desktop"
export HOME=$home XDG_RUNTIME_DIR=$home/run
unset XDG_CONFIG_HOME XDG_DATA_HOME XDG_CACHE_HOME
command=$home/devbox-desktop

"$command" system ping && fail "a ping was answered before the app ran"

"$program" &
app=$!
trap 'kill $app; wait $app || true; rm -rf "$home"' EXIT

for _ in $(seq 60); do
  "$command" system ping 2>/dev/null && break
  sleep 1
done
"$command" system ping
"$command" system capabilities
[ "$("$command" gateway list --json)" = '{"gateways":[]}' ] || fail "the gateway list is wrong"
[ "$("$command" session list --json)" = '{"sessions":[]}' ] || fail "the session list is wrong"

# The page answers these, and it loads after the socket is there.
for _ in $(seq 60); do
  "$command" pane list 2>/dev/null && break
  sleep 1
done
"$command" pane split --to right
panes=$("$command" pane list --json)
echo "$panes"
# As numbers, because macOS pads what wc prints.
[ "$(grep -o '"on_screen"' <<<"$panes" | wc -l)" -eq 2 ] || fail "a split didn't make two panes"
refused=$("$command" pane close --pane none 2>&1) && fail "a pane that isn't there was closed"
[[ $refused == *"no pane has the id"* ]] || fail "the wrong refusal: $refused"

unknown=$(send_unknown "$(find "$home" -name control.sock)")
[[ $unknown == *'"ok":false'*unknown-method* ]] || fail "an unknown method got: $unknown"

# `sudo` clears the environment, so it is given again.
denied=$(sudo -u nobody env HOME="$HOME" XDG_RUNTIME_DIR="$XDG_RUNTIME_DIR" "$command" system ping 2>&1) &&
  fail "another user reached the socket: $denied"
echo "Another user: $denied"
[[ $denied == *"permission denied"* ]] || fail "another user was stopped by something else"

"$command" system ping
