#!/usr/bin/env bash
# Puts the built hosts, Electron and the runner in one folder. usage: assemble.sh OUT
set -euo pipefail
spike=$(cd "$(dirname "$0")/.." && pwd); out=$1
bin=${CARGO_TARGET_DIR:-$spike/target}/release
mkdir -p "$out/electron"
[ "$(uname)" = Darwin ] && "$spike/update/build.sh" "$out/update"
for f in kit tauri-xterm native; do cp "$bin/$f" "$out/"; done
cp "$spike/kit/README.txt" "$out/"
cp -R "$spike/electron/node_modules/electron/dist/." "$out/electron/"
resources=$out/electron/resources
[ "$(uname)" = Darwin ] && resources=$out/electron/Electron.app/Contents/Resources
mkdir -p "$resources/app/node_modules"
cp "$spike/electron/"{main.js,preload.js,package.json} "$resources/app/"
cp -R "$spike/electron/node_modules/ws" "$resources/app/node_modules/"
cp -R "$spike/page/dist" "$resources/app/page"
