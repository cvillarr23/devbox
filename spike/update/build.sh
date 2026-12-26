#!/usr/bin/env bash
# Builds two versions of the update app, each signed ad hoc and with one self-made certificate. macOS only.
# usage: build.sh OUT   makes OUT/{adhoc,cert}/{1,2}/Kit Update.app
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); out=$1
work=$(mktemp -d); trap 'security delete-keychain "$work/kit.keychain" 2>/dev/null; rm -rf "$work"' EXIT

make_certificate() {
  cat > "$work/req.conf" <<'CONF'
[req]
distinguished_name = name
x509_extensions = signing
prompt = no
[name]
CN = Desktop spike kit
[signing]
basicConstraints = critical, CA:false
keyUsage = critical, digitalSignature
extendedKeyUsage = critical, codeSigning
CONF
  /usr/bin/openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -config "$work/req.conf" -keyout "$work/key.pem" -out "$work/cert.pem"
  /usr/bin/openssl pkcs12 -export -inkey "$work/key.pem" -in "$work/cert.pem" -out "$work/id.p12" -passout pass:kit
  # A keychain of its own, added to the search list only while this runs on a build machine.
  security create-keychain -p kit "$work/kit.keychain"
  security unlock-keychain -p kit "$work/kit.keychain"
  security import "$work/id.p12" -k "$work/kit.keychain" -P kit -T /usr/bin/codesign
  security set-key-partition-list -S apple-tool:,apple: -s -k kit "$work/kit.keychain" >/dev/null
  security list-keychains -d user -s "$work/kit.keychain" $(security list-keychains -d user | tr -d '"')
  identity=$(/usr/bin/openssl x509 -in "$work/cert.pem" -noout -fingerprint -sha1 | sed 's/.*=//; s/://g')
}

make_app() { # DIR VERSION IDENTITY
  local app="$1/Kit Update.app"
  mkdir -p "$app/Contents/MacOS"
  sed "s/VERSION/$2/" "$here/Info.plist" > "$app/Contents/Info.plist"
  # The version goes into the code as well, so the two binaries differ as real updates do.
  { cat "$here/main.swift"; echo "let build = \"$2\""; } > "$work/main.swift"
  swiftc -O -suppress-warnings -target arm64-apple-macos13 -o "$app/Contents/MacOS/kit-update" "$work/main.swift"
  codesign --force --identifier dev.devbox.kit.update --sign "$3" "$app"
  codesign -d -r- "$app" 2>&1 | tail -1
}

make_certificate
for version in 1 2; do
  make_app "$out/adhoc/$version" "$version" -
  make_app "$out/cert/$version" "$version" "$identity"
done
