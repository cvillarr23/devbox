#!/usr/bin/env bash
# Can version 2 of an app read what version 1 stored in the keychain? Prompts are off, so a prompt shows as an error.
# usage: check.sh DIR   (DIR from build.sh; macOS build machines only)
set -uo pipefail
dir=$1; app="$dir/installed/Kit Update.app"; run="$app/Contents/MacOS/kit-update"
install() { rm -rf "$app"; mkdir -p "$dir/installed"; ditto "$dir/$1/$2/Kit Update.app" "$app"; }
item=(-s dev.devbox.kit.update -a kit)

for signing in adhoc cert; do
  echo "== $signing"
  install $signing 1; echo "store by 1: $("$run" store)"; echo "read by 1:  $("$run" read)"
  security dump-keychain -a 2>/dev/null | grep -A60 '"svce"<blob>="dev.devbox.kit.update"' | grep -E "description|applications|requirement|cdhash|/Kit|partition" | head -20
  install $signing 2; echo "read by 2:  $("$run" read)"
  install $signing 1; echo "remove:     $("$run" remove)"
done
# Kept and read by Apple's own tool, whose signature doesn't change when the app is updated.
echo "== through /usr/bin/security"
security add-generic-password "${item[@]}" -w kept -T /usr/bin/security && echo "read: $(security find-generic-password "${item[@]}" -w 2>&1)"
security delete-generic-password "${item[@]}" >/dev/null 2>&1
