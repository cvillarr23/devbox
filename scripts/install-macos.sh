#!/usr/bin/env bash
# Install, upgrade or remove devbox natively on an Apple Silicon Mac: no Docker, no SSH.
#
#   scripts/install-macos.sh [--version X.Y.Z | --from-checkout [DIR]] [--port N] [--workspace DIR]
#                            [--no-remote-control] [--no-chrome]
#   scripts/install-macos.sh --uninstall [--purge]
#
# The gateway runs as you under launchd, on http://127.0.0.1:7680, and its sessions run your own
# claude and codex with your settings, plugins and MCP servers plus devbox's hooks and MCP server.
# Running it again upgrades in place and keeps sessions, logins and the access token.
# See docs/macos-native.md.
set -euo pipefail

DEVBOX_VERSION=0.2.10
REPO=cvillarr23/devbox
PREFIX="$HOME/Library/Application Support/devbox"
LABEL=io.github.cvillarr23.devbox
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG="$HOME/Library/Logs/devbox/gateway.log"

die() { echo "install-macos: $*" >&2; exit 1; }
log() { echo "install-macos: $*" >&2; }

usage() { sed -n '2,11s/^# \{0,1\}//p' "$0"; exit "${1:-0}"; }

version=$DEVBOX_VERSION checkout='' port='' workspace='' action=install purge=0 flags=()
while [ $# -gt 0 ]; do
  case $1 in
    --version) version=${2#v}; shift ;;
    --from-checkout)
      if [ $# -gt 1 ] && [ "${2#-}" = "$2" ]; then checkout=$2; shift
      else checkout=$(cd "$(dirname "$0")/.." && pwd); fi ;;
    --port) port=$2; shift ;;
    --workspace) workspace=$2; shift ;;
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

install() {
  check_mac
  port=${port:-$(installed DEVBOX_PORT)} workspace=${workspace:-$(installed DEVBOX_WORKSPACE)}
  port=${port:-7680} workspace=${workspace:-$HOME}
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
    --workspace "$workspace" --login-path "$(login_path)" ${flags[@]+"${flags[@]}"}
  start_gateway
  wait_healthy
  [ -z "$previous" ] || prune_releases "$release" "$PREFIX/$previous"
  echo
  echo "devbox is running: http://127.0.0.1:$port"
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
  if [ "$purge" = 1 ]; then
    rm -rf "$PREFIX" "$HOME/Library/Logs/devbox"
    echo "Removed devbox, its data and logs."
  else
    echo "Removed devbox. Kept sessions, logins and settings backups in $PREFIX (--purge removes them)."
  fi
}

"$action"
