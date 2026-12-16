#!/usr/bin/env bash
# Install, upgrade or remove devbox natively on an Apple Silicon Mac: no Docker, no SSH.
#
#   scripts/install-macos.sh [--version X.Y.Z | --from-checkout [DIR]] [--port N] [--workspace DIR]
#                            [--hostname NAME | --no-hostname] [--no-remote-control] [--no-chrome]
#   scripts/install-macos.sh --uninstall [--purge]
#
# The gateway runs as you under launchd, on http://127.0.0.1:7680, and its sessions run your own
# claude and codex with your settings, plugins and MCP servers plus devbox's hooks and MCP server.
# --hostname devbox.mac also serves it on https://devbox.mac/ through Caddy (asks for sudo).
# Running it again upgrades in place and keeps sessions, logins, the access token and settings.
# See docs/macos-native.md.
set -euo pipefail

DEVBOX_VERSION=0.2.10
REPO=cvillarr23/devbox
PREFIX="$HOME/Library/Application Support/devbox"
LABEL=io.github.cvillarr23.devbox
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/devbox/gateway.log"
HOSTS=${DEVBOX_HOSTS_FILE:-/etc/hosts}
HOSTS_BEGIN='# >>> devbox (install-macos.sh) >>>'
HOSTS_END='# <<< devbox <<<'
CADDY_PKI="$HOME/Library/Application Support/Caddy/pki/authorities/local"
CADDY_ROOT="$CADDY_PKI/root.crt"

die() { echo "install-macos: $*" >&2; exit 1; }
log() { echo "install-macos: $*" >&2; }

usage() { sed -n '2,12s/^# \{0,1\}//p' "$0"; exit "${1:-0}"; }

version=$DEVBOX_VERSION checkout='' port='' workspace='' hostname='' action=install purge=0 flags=()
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
    --no-remote-control|--no-chrome) flags+=("$1") ;;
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

check_mac() {
  [ "$(uname -s)" = Darwin ] || die "this installs devbox natively on macOS; on Linux use the Docker quickstart"
  [ "$(uname -m)" = arm64 ] || die "Apple Silicon only (this Mac is $(uname -m))"
  command -v brew >/dev/null || die "install Homebrew first: https://brew.sh"
}

brew_deps() {
  local missing=() f
  for f in python zellij ttyd; do brew list --formula "$f" >/dev/null 2>&1 || missing+=("$f"); done
  if [ ${#missing[@]} -gt 0 ]; then log "brew install ${missing[*]}"; brew install "${missing[@]}"; fi
}

# fetch_release DEST: unpack the source of the chosen tag or checkout into DEST.
fetch_release() {
  local dest=$1
  mkdir -p "$dest"
  if [ -n "$checkout" ]; then
    rsync -a --delete --exclude .git --exclude __pycache__ --exclude .venv "$checkout/" "$dest/"
  else
    curl -fsSL "https://github.com/$REPO/archive/refs/tags/v$version.tar.gz" | tar -xz --strip-components=1 -C "$dest" \
      || die "cannot download v$version"
  fi
  [ -f "$dest/app/native_install.py" ] || die "v$version predates native macOS support; pick a newer --version"
}

# The venv is rebuilt when requirements change or Homebrew moved the python it links to.
ensure_venv() {
  local release=$1 venv="$PREFIX/venv" stamp
  stamp=$(shasum -a 256 "$release/requirements.txt" | cut -d' ' -f1)
  if [ "$(cat "$venv/.requirements" 2>/dev/null)" = "$stamp" ] && "$venv/bin/python3" -c '' 2>/dev/null; then return; fi
  log "creating the Python environment"
  rm -rf "$venv"
  "$(brew --prefix)/bin/python3" -m venv "$venv"
  "$venv/bin/pip" install -q --disable-pip-version-check -r "$release/requirements.txt"
  echo "$stamp" > "$venv/.requirements"
}

# Your login shell's PATH, so the gateway finds claude, codex, node and the rest where you do.
login_path() {
  "${SHELL:-/bin/zsh}" -lc 'printf %s "$PATH"' 2>/dev/null </dev/null || printf %s "$PATH"
}

stop_gateway() {
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || launchctl bootout "user/$(id -u)/$LABEL" 2>/dev/null || true
}

# A GUI login has the gui domain (and the Keychain claude logs in with); a plain SSH login only user.
# A freshly bootstrapped agent was seen loaded but never started by RunAtLoad, so kickstart it.
start_gateway() {
  local domain="gui/$(id -u)"
  launchctl bootstrap "$domain" "$PLIST" 2>/dev/null || { domain="user/$(id -u)"; launchctl bootstrap "$domain" "$PLIST"; } \
    || die "launchctl could not load $PLIST"
  launchctl kickstart "$domain/$LABEL" >/dev/null || die "launchctl could not start $LABEL"
}

wait_healthy() {
  local i
  for i in $(seq 1 60); do
    curl -fsS "http://127.0.0.1:$port/healthz" >/dev/null 2>&1 && return
    sleep 0.5
  done
  tail -n 40 "$LOG" >&2 || true
  die "the gateway did not answer on 127.0.0.1:$port; log: $LOG"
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
    sudo cp "$tmp" "$HOSTS"  # cp keeps the file's owner and mode
    sudo dscacheutil -flushcache
    sudo killall -HUP mDNSResponder || true
  fi
  rm -f "$tmp"
}

# set_caddy_site [NAME PORT]: a devbox-owned site file the user's Caddyfile imports, or neither.
set_caddy_site() {
  local import
  caddy_files
  import="import $CADDY_SITE"
  if [ $# -gt 0 ]; then
    # No `bind`: macOS lets a non-root process listen below 1024 only on all addresses, so binding
    # 127.0.0.1:443 is refused. Caddy listens everywhere and drops every client but this Mac.
    printf '# Written by devbox scripts/install-macos.sh; --uninstall removes it.\n%s {\n\ttls internal\n\t@remote not remote_ip 127.0.0.1/8 ::1\n\tabort @remote\n\treverse_proxy 127.0.0.1:%s\n}\n' \
      "$1" "$2" > "$CADDY_SITE"
    touch "$CADDYFILE"
    grep -qxF "$import" "$CADDYFILE" || printf '\n%s\n' "$import" >> "$CADDYFILE"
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
  die "Caddy did not write its local CA under $CADDY_PKI; see \"Friendly URL\" in docs/macos-native.md"
}

# trust_caddy_ca: caddy trust can still lose a race with Caddy, so retry with a growing pause.
# A CI runner has no keychain prompt to answer; check_hostname there trusts Caddy's root with --cacert instead.
trust_caddy_ca() {
  local i
  if [ -n "${CI:-}" ]; then log "CI: skipping caddy trust; the check uses --cacert with Caddy's root"; return; fi
  log "trusting Caddy's local CA in your keychain and Firefox (sudo)"
  for i in 1 2 3 4 5; do
    caddy trust && return
    log "caddy trust failed (attempt $i of 5); retrying"
    sleep "$((i * 2))"
  done
  die "caddy trust failed; see \"Friendly URL\" in docs/macos-native.md"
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

# check_hostname: devbox's own /healthz answers through Caddy, not a Caddy error page.
# Caddy issues the site certificate after it starts, so poll with a growing pause for about 30s.
check_hostname() {
  local i
  for i in $(seq 1 15); do
    curl -fsS --cacert "$CADDY_ROOT" "https://$hostname/healthz" 2>/dev/null | grep -q '"ok": true' && return
    sleep "$(( i < 5 ? 1 : 3 ))"
  done
  hostname_diagnostics
  die "https://$hostname/ does not reach devbox; see \"Friendly URL\" in docs/macos-native.md"
}

setup_hostname() {
  local missing=() f
  for f in caddy nss; do brew list --formula "$f" >/dev/null 2>&1 || missing+=("$f"); done
  if [ ${#missing[@]} -gt 0 ]; then log "brew install ${missing[*]}"; brew install "${missing[@]}"; fi
  set_hosts "$hostname"
  set_caddy_site "$hostname" "$port"
  caddy validate --config "$CADDYFILE" --adapter caddyfile >/dev/null 2>&1 \
    || die "$CADDYFILE does not validate with devbox's site; run: caddy validate --config $CADDYFILE"
  brew services restart caddy >/dev/null
  wait_for_caddy_ca
  trust_caddy_ca
  check_hostname
}

install() {
  check_mac
  port=${port:-$(installed DEVBOX_PORT)} workspace=${workspace:-$(installed DEVBOX_WORKSPACE)}
  port=${port:-7680} workspace=${workspace:-$HOME}
  hostname=${hostname:-$(installed DEVBOX_PUBLIC_URL)} hostname=${hostname#https://} hostname=${hostname%/}
  [ "$hostname" != none ] || hostname=''
  [ -z "$hostname" ] || valid_hostname "$hostname" || die "--hostname wants a lower-case DNS name like devbox.mac"
  brew_deps
  mkdir -p "$PREFIX/releases"
  local name previous release
  name=$([ -n "$checkout" ] && echo "checkout-$(date +%Y%m%d%H%M%S)" || echo "v$version")
  previous=$(readlink "$PREFIX/current" 2>/dev/null || true)
  release="$PREFIX/releases/$name"
  rm -rf "$release.tmp"
  fetch_release "$release.tmp"
  # From here the old gateway is down: the release it runs from and the venv may be replaced.
  stop_gateway
  rm -rf "$release"
  mv "$release.tmp" "$release"
  ln -sfn "releases/$name" "$PREFIX/current.tmp" && mv -fh "$PREFIX/current.tmp" "$PREFIX/current"
  ensure_venv "$release"
  "$PREFIX/venv/bin/python3" "$PREFIX/current/app/native_install.py" install --prefix "$PREFIX" --port "$port" \
    --workspace "$workspace" --login-path "$(login_path)" ${hostname:+--public-url "https://$hostname"} \
    ${flags[@]+"${flags[@]}"}
  start_gateway
  wait_healthy
  if [ -n "$hostname" ]; then setup_hostname; else set_hosts; set_caddy_site; fi
  [ -z "$previous" ] || prune_releases "$release" "$PREFIX/$previous"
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
