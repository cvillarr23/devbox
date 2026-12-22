#!/usr/bin/env bash
# Create (or update) an unprivileged account on an SSH target for devbox sessions, on Linux or
# macOS, and authorize one public key for it with `restrict,pty` (no port, agent or X11
# forwarding). Run it on the target as root (sudo). Safe to re-run.
#
#   sudo scripts/setup-ssh-target.sh --pubkey devbox.pub [--user devbox] [--group systemd-journal]...
#   ssh-keygen -y -f key | sudo scripts/setup-ssh-target.sh --pubkey -
#
# The key replaces the account's authorized_keys (it is devbox's account, not a person's).
# The account gets no sudo and no admin rights; it refuses to set up a user that is in a
# group that amounts to root (sudo, wheel, admin, docker, lxd, ...) unless --allow-privileged.
# Privileged access belongs behind `devbox ssh-elevated` instead; see docs/reference/configuration.md.
set -euo pipefail

user=devbox
pubkey=
groups=()
allow_privileged=0
PRIVILEGED='^(root|sudo|wheel|admin|docker|lxd|incus|libvirt|disk)$'

usage() { sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }
while [ $# -gt 0 ]; do
  case "$1" in
    --user) user=${2:?}; shift 2 ;;
    --pubkey) pubkey=${2:?}; shift 2 ;;
    --group) groups+=("${2:?}"); shift 2 ;;
    --allow-privileged) allow_privileged=1; shift ;;
    -h|--help) usage ;;
    *) echo "unknown argument: $1" >&2; usage 2 ;;
  esac
done
[ -n "$pubkey" ] || { echo "--pubkey FILE (or -) is required" >&2; usage 2; }
[[ "$user" =~ ^[a-z_][a-z0-9_-]*$ ]] || { echo "invalid user name: $user" >&2; exit 2; }
[ "$(id -u)" = 0 ] || { echo "run as root (sudo)" >&2; exit 1; }

if [ "$pubkey" = - ]; then key=$(cat); else key=$(cat "$pubkey"); fi
key=$(printf '%s\n' "$key" | grep -v '^[[:space:]]*\(#\|$\)' || true)
[ "$(printf '%s\n' "$key" | grep -c .)" = 1 ] || { echo "expected exactly one public key" >&2; exit 2; }
case "$key" in ssh-*|ecdsa-*|sk-*) ;; *) echo "not an OpenSSH public key (options are added here)" >&2; exit 2 ;; esac

if [ "$allow_privileged" = 0 ]; then
  for g in "${groups[@]+"${groups[@]}"}"; do
    [[ "$g" =~ $PRIVILEGED ]] && { echo "group $g would make $user privileged (--allow-privileged to force)" >&2; exit 2; }
  done
fi

os=$(uname -s)
case "$os" in
  Linux)
    if ! id "$user" >/dev/null 2>&1; then
      useradd --create-home --shell /bin/bash --user-group "$user"
      passwd -l "$user" >/dev/null   # key-only; no password login
      echo "created $user"
    fi
    for g in "${groups[@]+"${groups[@]}"}"; do
      getent group "$g" >/dev/null || { echo "no group $g on this host" >&2; exit 1; }
      usermod -aG "$g" "$user"
    done
    home=$(getent passwd "$user" | cut -d: -f6)
    primary=$(id -gn "$user")
    ;;
  Darwin)
    if ! id "$user" >/dev/null 2>&1; then
      # A standard (non-admin) account with a random password nobody keeps: key-only login.
      sysadminctl -addUser "$user" -fullName "devbox" -shell /bin/zsh \
        -password "$(LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 32)" >/dev/null 2>&1
      createhomedir -c -u "$user" >/dev/null 2>&1 || true
      echo "created $user"
    fi
    for g in "${groups[@]+"${groups[@]}"}"; do
      dseditgroup -o edit -a "$user" -t user "$g"
    done
    # With Remote Login limited to some users, only members of com.apple.access_ssh may log in.
    if dseditgroup -o read com.apple.access_ssh >/dev/null 2>&1; then
      dseditgroup -o edit -a "$user" -t user com.apple.access_ssh
    fi
    home=$(dscl . -read "/Users/$user" NFSHomeDirectory | awk '{print $2}')
    primary=$(id -gn "$user")
    ;;
  *) echo "unsupported OS: $os (Linux and macOS only)" >&2; exit 1 ;;
esac

if [ "$allow_privileged" = 0 ]; then
  for g in $(id -Gn "$user"); do
    [[ "$g" =~ $PRIVILEGED ]] && { echo "$user is in group $g, which amounts to root; remove it or pass --allow-privileged" >&2; exit 1; }
  done
fi
[ -d "$home" ] || { echo "no home directory for $user" >&2; exit 1; }

install -d -m 700 -o "$user" -g "$primary" "$home/.ssh"
tmp=$(mktemp "$home/.ssh/authorized_keys.XXXXXX")
printf 'restrict,pty %s\n' "$key" > "$tmp"
chown "$user:$primary" "$tmp"
chmod 600 "$tmp"
mv -f "$tmp" "$home/.ssh/authorized_keys"
echo "authorized the key for $user ($home/.ssh/authorized_keys, restrict,pty)"
echo "groups: $(id -Gn "$user")"
