#!/usr/bin/env bash
# Install, upgrade or remove devbox natively on an Apple Silicon Mac: no Docker, no SSH.
#
#   scripts/install-macos.sh [--version X.Y.Z | --from-checkout [DIR]] [--port N] [--workspace DIR]
#                            [--hostname NAME | --no-hostname] [--[no-]remote-control] [--[no-]chrome]
#                            [--require-verified] [--unattended] [--status-file FILE]
#   scripts/install-macos.sh --uninstall [--purge]
#
# The gateway runs as you under launchd, on http://127.0.0.1:7680, and its sessions run your own
# claude and codex with your settings, plugins and MCP servers plus devbox's hooks and MCP server.
# --hostname devbox.mac also serves it on https://devbox.mac/ through Caddy (asks for sudo).
# Running it again upgrades in place and keeps sessions, logins, the access token and settings;
# a release whose gateway does not come up is rolled back to the one before it (exit status 3).
# Releases are checked against their signed SHA256SUMS; --require-verified refuses one without them.
# --unattended never prompts and fails instead of asking for sudo. See docs/install/macos-native.md.
set -euo pipefail

DEVBOX_VERSION=0.32.107
REPO=cvillarr23/devbox
PREFIX=${DEVBOX_PREFIX:-"$HOME/Library/Application Support/devbox"}  # a shorter path keeps the control socket bindable
case "$PREFIX" in /*) ;; *) echo "install-macos: DEVBOX_PREFIX must be an absolute path, not $PREFIX" >&2; exit 1 ;; esac
LABEL=io.github.cvillarr23.devbox
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/devbox/gateway.log"
HOSTS=${DEVBOX_HOSTS_FILE:-/etc/hosts}
HOSTS_BEGIN='# >>> devbox (install-macos.sh) >>>'
HOSTS_END='# <<< devbox <<<'
CADDY_PKI="$HOME/Library/Application Support/Caddy/pki/authorities/local"
CADDY_ROOT="$CADDY_PKI/root.crt"
RELEASE_BASE=${DEVBOX_RELEASE_BASE:-https://github.com/$REPO/releases/download}
# The key scripts/release.sh's CI signs each release's SHA256SUMS with (.github/workflows/release-assets.yaml).
MINISIGN_PUBKEY=RWReS++blkdCYO7fAu2/0kx7zG+U4STd0Bs91LoGhEe6o9Bfr4A+aV08

# die MESSAGE: stop, recording the failure for --status-file (status is defined below).
die() { echo "install-macos: $*" >&2; [ -z "$status_file" ] || status failed "$*"; exit 1; }
log() { echo "install-macos: $*" >&2; }

usage() { sed -n '2,15s/^# \{0,1\}//p' "$0"; exit "${1:-0}"; }

version=$DEVBOX_VERSION checkout='' port='' workspace='' hostname='' action=install purge=0 flags=() flags_given=0
require_verified=0 unattended=0 status_file=''
while [ $# -gt 0 ]; do
  case $1 in
    --version) version=${2#v}; shift ;;
    --from-checkout)
      if [ $# -gt 1 ] && [ "${2#-}" = "$2" ]; then checkout=$2; shift
      else checkout=$(cd "$(dirname "$0")/.." && pwd); fi ;;
    --port) port=$2; shift ;;
    --workspace) workspace=$2; shift ;;
    --hostname) hostname=$2; shift ;;
    --no-hostname) hostname=none ;;
    --no-remote-control|--no-chrome) flags+=("$1"); flags_given=1 ;;
    --remote-control|--chrome) flags_given=1 ;;
    --require-verified) require_verified=1 ;;
    --unattended) unattended=1 ;;
    --status-file) status_file=$2; shift ;;
    --uninstall) action=uninstall ;;
    --purge) purge=1 ;;
    -h|--help) usage ;;
    *) echo "install-macos: unknown option $1" >&2; usage 2 ;;
  esac
  shift
done

# installed SETTING: a value the installed LaunchAgent has, so an upgrade keeps --port and --workspace.
# PlistBuddy prints its errors ("File Doesn't Exist, Will Create") on stdout, so use its output only on success.
installed() {
  local value
  [ -f "$PLIST" ] || return 0
  value=$(/usr/libexec/PlistBuddy -c "Print :EnvironmentVariables:$1" "$PLIST" 2>/dev/null) && printf %s "$value"
  return 0
}

# Without DEVBOX_PREFIX, an update or uninstall finds the prefix the installed LaunchAgent was set up with.
if [ -z "${DEVBOX_PREFIX:-}" ] && [ -n "$(installed DEVBOX_BIN_DIR)" ]; then PREFIX=$(dirname "$(installed DEVBOX_BIN_DIR)"); fi

check_mac() {
  [ "$(uname -s)" = Darwin ] || die "this installs devbox natively on macOS; on Linux use the Docker quickstart"
  [ "$(uname -m)" = arm64 ] || die "Apple Silicon only (this Mac is $(uname -m))"
  command -v brew >/dev/null || die "install Homebrew first: https://brew.sh"
}

brew_deps() {
  local missing=() f
  local formulas=(python zellij ttyd)
  [ -n "$checkout" ] || formulas+=(minisign)
  for f in "${formulas[@]}"; do brew list --formula "$f" >/dev/null 2>&1 || missing+=("$f"); done
  if [ ${#missing[@]} -gt 0 ]; then log "brew install ${missing[*]}"; brew install "${missing[@]}"; fi
}

# as_root CMD...: sudo, which --unattended may not prompt for: an update the gateway started has nobody to ask.
as_root() {
  if [ "$unattended" = 1 ]; then
    sudo -n "$@" 2>/dev/null || die "needs sudo for: $*; run scripts/install-macos.sh by hand"
  else
    sudo "$@"
  fi
}

# status STATE [ERROR]: the outcome for --status-file, which the gateway shows after it restarts.
status() {
  [ -n "$status_file" ] || return 0
  local error=${2:-}
  error=${error//\\/\\\\} error=${error//\"/\\\"}
  mkdir -p "$(dirname "$status_file")"
  printf '{"from": "%s", "to": "%s", "state": "%s", "error": "%s", "at": %s}\n' \
    "${previous_name:-}" "${name:-}" "$1" "$error" "$(date +%s)" > "$status_file.tmp"
  mv -f "$status_file.tmp" "$status_file"
}

# download URL FILE: 0 when fetched, 2 when the server has no such file, 1 for any other failure.
download() {
  local url=$1 out=$2 code
  if [ "${url#file://}" != "$url" ]; then  # a release served from disk, as the tests and CI do
    [ -e "${url#file://}" ] || return 2
    cp "${url#file://}" "$out"
    return
  fi
  code=$(curl -sSL -o "$out" -w '%{http_code}' "$url" 2>/dev/null) || true
  case $code in 200) return 0 ;; 404) return 2 ;; *) return 1 ;; esac
}

# trusted_key: the pinned key. DEVBOX_MINISIGN_PUBKEY replaces it only for a run by hand or a test:
# an unattended or --require-verified run (the auto-update) never lets its environment swap the trust anchor.
trusted_key() {
  if [ "$unattended" = 0 ] && [ "$require_verified" = 0 ] && [ -n "${DEVBOX_MINISIGN_PUBKEY:-}" ]; then
    echo "$DEVBOX_MINISIGN_PUBKEY"
  else
    echo "$MINISIGN_PUBKEY"
  fi
}

# verify_release DIR: DIR's SHA256SUMS carries the release key's signature and lists its tarball's hash.
verify_release() {
  local dir=$1 tarball=devbox-$version.tar.gz
  minisign -Vq -P "$(trusted_key)" -m "$dir/SHA256SUMS" -x "$dir/SHA256SUMS.minisig" >/dev/null 2>&1 \
    || die "v$version: SHA256SUMS is not signed by devbox's release key; refusing it"
  grep -q "  $tarball\$" "$dir/SHA256SUMS" || die "v$version: SHA256SUMS does not list $tarball"
  (cd "$dir" && grep "  $tarball\$" SHA256SUMS | shasum -a 256 -c - >/dev/null 2>&1) \
    || die "v$version: $tarball does not match its checksum; refusing it"
}

# fetch_verified DEST: download the tag's signed release assets, check them and only then unpack.
# A release without SHA256SUMS (every one before signing began) is only installed by hand, with a warning.
fetch_verified() {
  local dest=$1 dl rc=0
  dl=$(mktemp -d)
  download "$RELEASE_BASE/v$version/SHA256SUMS" "$dl/SHA256SUMS" || rc=$?
  if [ $rc = 2 ]; then
    rm -rf "$dl"
    [ "$require_verified" = 0 ] || die "v$version has no signed SHA256SUMS; refusing an unverified release"
    log "WARNING: v$version has no signed checksums; installing it unverified"
    curl -fsSL "https://github.com/$REPO/archive/refs/tags/v$version.tar.gz" | tar -xz --strip-components=1 -C "$dest" \
      || die "cannot download v$version"
    return
  fi
  [ $rc = 0 ] || die "cannot download v$version's SHA256SUMS"
  download "$RELEASE_BASE/v$version/SHA256SUMS.minisig" "$dl/SHA256SUMS.minisig" \
    || die "v$version: cannot download SHA256SUMS.minisig"
  download "$RELEASE_BASE/v$version/devbox-$version.tar.gz" "$dl/devbox-$version.tar.gz" \
    || die "cannot download devbox-$version.tar.gz"
  verify_release "$dl"
  tar -xzf "$dl/devbox-$version.tar.gz" --strip-components=1 -C "$dest" || die "cannot unpack devbox-$version.tar.gz"
  rm -rf "$dl"
}

# fetch_release DEST: unpack the source of the chosen tag or checkout into DEST.
fetch_release() {
  local dest=$1
  mkdir -p "$dest"
  if [ -n "$checkout" ]; then
    rsync -a --delete --exclude .git --exclude __pycache__ --exclude .venv "$checkout/" "$dest/"
  else
    fetch_verified "$dest"
  fi
  [ -f "$dest/app/native_install.py" ] || die "v$version predates native macOS support; pick a newer --version"
}

# The venv is rebuilt when requirements change or Homebrew moved the python it links to.
# Each step returns on failure, because a failed upgrade is rolled back rather than left half-done.
ensure_venv() {
  local release=$1 venv="$PREFIX/venv" stamp
  stamp=$(shasum -a 256 "$release/requirements.txt" | cut -d' ' -f1)
  if [ "$(cat "$venv/.requirements" 2>/dev/null)" = "$stamp" ] && "$venv/bin/python3" -c '' 2>/dev/null; then return; fi
  log "creating the Python environment"
  rm -rf "$venv"
  "$(brew --prefix)/bin/python3" -m venv "$venv" || return
  "$venv/bin/pip" install -q --disable-pip-version-check -r "$release/requirements.txt" || return
  echo "$stamp" > "$venv/.requirements"
}

# Your login shell's PATH, so the gateway finds claude, codex, node and the rest where you do.
login_path() {
  "${SHELL:-/bin/zsh}" -lc 'printf %s "$PATH"' 2>/dev/null </dev/null || printf %s "$PATH"
}

# loaded: the gateway's job is still known to launchd, in either domain.
loaded() {
  launchctl print "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || launchctl print "user/$(id -u)/$LABEL" >/dev/null 2>&1
}

# bootout can return while the old gateway and its terminals are still exiting, and bootstrapping the
# same label then fails with "Bootstrap failed: 5: Input/output error". Wait up to 30s for it to go.
stop_gateway() {
  local i
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || launchctl bootout "user/$(id -u)/$LABEL" 2>/dev/null || true
  for i in $(seq 1 60); do
    loaded || return 0
    sleep 0.5
  done
  log "$LABEL is still loaded 30s after bootout; starting anyway"
}

# A GUI login has the gui domain (and the Keychain claude logs in with); a plain SSH login only user.
# A freshly bootstrapped agent was seen loaded but never started by RunAtLoad, so kickstart it.
# The domain is chosen once, so a transient gui failure never lands the gateway in user, without the Keychain.
# Bootstrap is retried for up to 20s: a job still being torn down refuses it with error 5 for a while.
start_gateway() {
  local domain="gui/$(id -u)" error i
  launchctl print "$domain" >/dev/null 2>&1 || domain="user/$(id -u)"
  for i in $(seq 1 10); do
    error=$(launchctl bootstrap "$domain" "$PLIST" 2>&1) && { error=; break; }
    sleep 2
  done
  [ -z "$error" ] || { start_error="launchctl could not load $PLIST: $error"; log "$start_error"; return 1; }
  launchctl kickstart "$domain/$LABEL" >/dev/null || { start_error="launchctl could not start $LABEL"; log "$start_error"; return 1; }
}

# healthy: the gateway answers /healthz within 60s.
healthy() {
  local i
  for i in $(seq 1 120); do
    curl -fsS "http://127.0.0.1:$port/healthz" >/dev/null 2>&1 && return
    sleep 0.5
  done
  tail -n 40 "$LOG" >&2 || true
  start_error="no /healthz answer within 60s"
  return 1
}

# activate RELEASE: point current at releases/RELEASE and set it up: venv, shims, hooks and the LaunchAgent.
# It runs where set -e does not apply (start), so each step returns on failure.
activate() {
  ln -sfn "releases/$1" "$PREFIX/current.tmp" && mv -fh "$PREFIX/current.tmp" "$PREFIX/current" || return
  ensure_venv "$PREFIX/releases/$1" || return
  "$PREFIX/venv/bin/python3" "$PREFIX/current/app/native_install.py" install --prefix "$PREFIX" --port "$port" \
    --workspace "$workspace" --login-path "$(login_path)" ${hostname:+--public-url "https://$hostname"} \
    ${flags[@]+"${flags[@]}"}
}

# start RELEASE: activate it and start its gateway; true once /healthz answers, within 60s.
# start_error says which step failed, for roll_back's message.
start() {
  start_error="setting up the release failed"
  activate "$1" && start_gateway && healthy
}

# roll_back: the new release did not come up, so bring the previous release back and drop the new one.
roll_back() {
  local error="$name did not start: ${start_error:-no /healthz answer within 60s}"
  [ -n "$previous_name" ] && [ "$previous_name" != "$name" ] || die "$error; log: $LOG"
  log "$error; rolling back to $previous_name"
  stop_gateway
  start "$previous_name" || die "$error, and $previous_name did not come back either ($start_error); log: $LOG"
  rm -rf "$PREFIX/releases/$name"
  status rolled_back "$error"
  log "rolled back to $previous_name; log: $LOG"
  exit 3
}

# Keep the active release and the one before it; running sessions may still reference it.
prune_releases() {
  local active=$1 previous=${2:-} r
  for r in "$PREFIX"/releases/*; do
    [ "$r" = "$active" ] || [ "$r" = "$previous" ] || rm -rf "$r"
  done
}

# Friendly URL: /etc/hosts names the Mac's loopback, Caddy serves it over HTTPS with its own local CA.
# HTTPS rather than http://NAME because only a secure context may use the clipboard API.

valid_hostname() {
  [[ $1 =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$ ]] && [ "$1" != localhost ]
}

caddy_files() {
  CADDYFILE="$(brew --prefix)/etc/Caddyfile" CADDY_SITE="$(brew --prefix)/etc/devbox.caddy"
}

# set_hosts [NAME]: devbox's marked block in /etc/hosts names NAME, or is removed without NAME.
set_hosts() {
  local tmp
  tmp=$(mktemp)
  sed "/^$HOSTS_BEGIN\$/,/^$HOSTS_END\$/d" "$HOSTS" > "$tmp"
  if [ -n "${1:-}" ]; then printf '%s\n127.0.0.1 %s\n::1 %s\n%s\n' "$HOSTS_BEGIN" "$1" "$1" "$HOSTS_END" >> "$tmp"; fi
  if ! cmp -s "$tmp" "$HOSTS"; then
    log "updating $HOSTS (sudo)"
    as_root cp "$tmp" "$HOSTS"  # cp keeps the file's owner and mode
    as_root dscacheutil -flushcache
    as_root killall -HUP mDNSResponder || true
  fi
  rm -f "$tmp"
}

# set_caddy_site [NAME PORT]: a devbox-owned site file the user's Caddyfile imports, or neither.
# caddy_changed says whether it wrote anything, so an unchanged site needs no Caddy restart.
set_caddy_site() {
  local import site
  caddy_files
  import="import $CADDY_SITE"
  caddy_changed=0
  if [ $# -gt 0 ]; then
    # No `bind`: macOS lets a non-root process listen below 1024 only on all addresses, so binding
    # 127.0.0.1:443 is refused. Caddy listens everywhere and drops every client but this Mac.
    site=$(printf '# Written by devbox scripts/install-macos.sh; --uninstall removes it.\n%s {\n\ttls internal\n\t@remote not remote_ip 127.0.0.1/8 ::1\n\tabort @remote\n\treverse_proxy 127.0.0.1:%s\n}' \
      "$1" "$2")
    if [ "$(cat "$CADDY_SITE" 2>/dev/null)" != "$site" ]; then printf '%s\n' "$site" > "$CADDY_SITE"; caddy_changed=1; fi
    touch "$CADDYFILE"
    grep -qxF "$import" "$CADDYFILE" || { printf '\n%s\n' "$import" >> "$CADDYFILE"; caddy_changed=1; }
  elif [ -f "$CADDY_SITE" ]; then
    rm -f "$CADDY_SITE"
    if [ -f "$CADDYFILE" ]; then
      grep -vxF "$import" "$CADDYFILE" > "$CADDYFILE.devbox-tmp" || true
      mv "$CADDYFILE.devbox-tmp" "$CADDYFILE"
    fi
    brew services restart caddy >/dev/null 2>&1 || true
  fi
}

# caddy_ca_ready: Caddy writes the root and intermediate keys separately, so root.crt alone is not the whole CA.
caddy_ca_ready() {
  local f
  for f in root.crt root.key intermediate.crt intermediate.key; do [ -s "$CADDY_PKI/$f" ] || return 1; done
}

wait_for_caddy_ca() {
  local i
  for i in $(seq 1 120); do caddy_ca_ready && return; sleep 0.5; done
  die "Caddy did not write its local CA under $CADDY_PKI; see \"Friendly URL\" in docs/install/macos-native.md"
}

# trust_caddy_ca: caddy trust can still lose a race with Caddy, so retry with a growing pause.
# A CI runner has no keychain prompt to answer; check_hostname there trusts Caddy's root with --cacert instead.
trust_caddy_ca() {
  local i
  if [ -n "${CI:-}" ]; then log "CI: skipping caddy trust; the check uses --cacert with Caddy's root"; return; fi
  if security verify-cert -c "$CADDY_ROOT" >/dev/null 2>&1; then return; fi
  [ "$unattended" = 0 ] || die "needs sudo for: caddy trust; run scripts/install-macos.sh by hand"
  log "trusting Caddy's local CA in your keychain and Firefox (sudo)"
  for i in 1 2 3 4 5; do
    caddy trust && return
    log "caddy trust failed (attempt $i of 5); retrying"
    sleep "$((i * 2))"
  done
  die "caddy trust failed; see \"Friendly URL\" in docs/install/macos-native.md"
}

# hostname_diagnostics: what a reader needs to see why https://NAME/ does not reach devbox.
hostname_diagnostics() {
  {
    echo "--- curl -v https://$hostname/healthz"
    curl -v --cacert "$CADDY_ROOT" "https://$hostname/healthz" 2>&1 || true
    echo "--- certificate Caddy serves"
    openssl s_client -connect 127.0.0.1:443 -servername "$hostname" </dev/null 2>&1 | head -n 40 || true
    echo "--- $HOSTS devbox block"
    sed -n "/^$HOSTS_BEGIN\$/,/^$HOSTS_END\$/p" "$HOSTS"
    echo "--- Caddy log"
    tail -n 50 "$(brew --prefix)"/var/log/caddy.log "$(brew --prefix)"/var/log/caddy*.log 2>/dev/null || echo "(no Caddy log found)"
  } >&2
}

hostname_answers() {
  curl -fsS --cacert "$CADDY_ROOT" "https://$hostname/healthz" 2>/dev/null | grep -q '"ok": true'
}

# check_hostname: devbox's own /healthz answers through Caddy, not a Caddy error page.
# Caddy issues the site certificate after it starts, so poll with a growing pause for about 30s.
check_hostname() {
  local i
  for i in $(seq 1 15); do
    hostname_answers && return
    sleep "$(( i < 5 ? 1 : 3 ))"
  done
  hostname_diagnostics
  die "https://$hostname/ does not reach devbox; see \"Friendly URL\" in docs/install/macos-native.md"
}

setup_hostname() {
  local missing=() f
  for f in caddy nss; do brew list --formula "$f" >/dev/null 2>&1 || missing+=("$f"); done
  if [ ${#missing[@]} -gt 0 ]; then log "brew install ${missing[*]}"; brew install "${missing[@]}"; fi
  set_hosts "$hostname"
  set_caddy_site "$hostname" "$port"
  caddy validate --config "$CADDYFILE" --adapter caddyfile >/dev/null 2>&1 \
    || die "$CADDYFILE does not validate with devbox's site; run: caddy validate --config $CADDYFILE"
  # Unchanged and already answering: nothing to restart or trust, so an upgrade needs no sudo here.
  if [ "$caddy_changed" = 1 ] || ! hostname_answers; then
    brew services restart caddy >/dev/null
    wait_for_caddy_ca
    trust_caddy_ca
  fi
  check_hostname
}

install() {
  check_mac
  port=${port:-$(installed DEVBOX_PORT)} workspace=${workspace:-$(installed DEVBOX_WORKSPACE)}
  port=${port:-7680} workspace=${workspace:-$HOME}
  hostname=${hostname:-$(installed DEVBOX_PUBLIC_URL)} hostname=${hostname#https://} hostname=${hostname%/}
  [ "$flags_given" = 1 ] || read -ra flags <<< "$(installed DEVBOX_INSTALL_FLAGS)"
  [ "$hostname" != none ] || hostname=''
  [ -z "$hostname" ] || valid_hostname "$hostname" || die "--hostname wants a lower-case DNS name like devbox.mac"
  brew_deps
  mkdir -p "$PREFIX/releases"
  local release
  name=$([ -n "$checkout" ] && echo "checkout-$(date +%Y%m%d%H%M%S)" || echo "v$version")
  previous_name=$(readlink "$PREFIX/current" 2>/dev/null || true) previous_name=${previous_name#releases/}
  release="$PREFIX/releases/$name"
  status running
  rm -rf "$release.tmp"
  fetch_release "$release.tmp"
  # From here the old gateway is down: the release it runs from and the venv may be replaced.
  stop_gateway
  rm -rf "$release"
  mv "$release.tmp" "$release"
  start "$name" || roll_back
  if [ -n "$hostname" ]; then setup_hostname; else set_hosts; set_caddy_site; fi
  [ -z "$previous_name" ] || prune_releases "$release" "$PREFIX/releases/$previous_name"
  status ok
  echo
  echo "devbox is running: http://127.0.0.1:$port"
  if [ -n "$hostname" ]; then
    echo "                   https://$hostname/"
    echo "Firefox: if it warns about the certificate, set security.enterprise_roots.enabled=true in about:config,"
    echo "or import $CADDY_ROOT under Settings > Certificates > Authorities."
  fi
  echo "Access token: $PREFIX/data/access-token  (pbcopy < \"$PREFIX/data/access-token\")"
  case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) echo "Add ~/.local/bin to your PATH for the devbox CLIs." ;; esac
}

uninstall() {
  stop_gateway
  if [ -x "$PREFIX/venv/bin/python3" ] && [ -f "$PREFIX/current/app/native_install.py" ]; then
    "$PREFIX/venv/bin/python3" "$PREFIX/current/app/native_install.py" uninstall --prefix "$PREFIX"
  else
    log "no install found under $PREFIX; removing the LaunchAgent only"
    rm -f "$PLIST"
  fi
  rm -rf "$PREFIX/releases" "$PREFIX/current" "$PREFIX/venv" "$PREFIX/bin" "$PREFIX/control.sock"
  if grep -qxF "$HOSTS_BEGIN" "$HOSTS"; then set_hosts; fi
  if command -v brew >/dev/null; then
    caddy_files
    if [ -f "$CADDY_SITE" ]; then
      set_caddy_site
      echo "Removed the friendly hostname. Caddy and its trusted CA stay; to remove them:"
      echo "  caddy untrust && brew services stop caddy && brew uninstall caddy nss"
    fi
  fi
  if [ "$purge" = 1 ]; then
    rm -rf "$PREFIX" "$HOME/Library/Logs/devbox"
    echo "Removed devbox, its data and logs."
  else
    echo "Removed devbox. Kept sessions, logins and settings backups in $PREFIX (--purge removes them)."
  fi
}

# Sourced by tests for its functions; run as a script it acts.
[ "${BASH_SOURCE[0]}" != "$0" ] || "$action"
