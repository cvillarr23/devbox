#!/usr/bin/env bash
# Takes CI's pictures of the window on Linux, in light and dark. Run from desktop/, inside xvfb-run.
# A blank picture fails: it shows nothing about the window.
#
#   scripts/capture-window.sh light|dark [APP] [NAME]
#
# APP is the program to open, the debug build by default. NAME names the picture.
set -euo pipefail

mode=$1
program=${2:-target/debug/devbox-desktop}
picture=pictures/${3:-linux}-$mode.png

# A virtual display has no GPU, and WebKitGTK paints black there with GPU compositing on.
export WEBKIT_DISABLE_COMPOSITING_MODE=1 WEBKIT_DISABLE_DMABUF_RENDERER=1
[ "$mode" = dark ] && export GTK_THEME=Adwaita:dark || export GTK_THEME=Adwaita

drawn() {
  import -window root "$picture"
  [ "$(identify -format %k "$picture")" -gt 16 ]
}

mkdir -p pictures
"$program" &
app=$!
trap 'kill $app' EXIT
for _ in $(seq 30); do
  sleep 2
  drawn && exit 0
done
xwininfo -root -tree
echo "the window drew nothing in 60 s" >&2
exit 1
