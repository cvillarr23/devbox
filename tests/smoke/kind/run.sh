#!/usr/bin/env bash
# Deploy the devbox-ci:kind image into a running kind cluster under config/seccomp-kubernetes.json
# and run the container smoke test against it. For throwaway clusters only.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../../.."
cluster="${KIND_CLUSTER:-devbox}"

install_profile() {
  local node
  for node in $(kind get nodes --name "$cluster"); do
    docker exec "$node" mkdir -p /var/lib/kubelet/seccomp
    docker cp config/seccomp-kubernetes.json "$node:/var/lib/kubelet/seccomp/devbox.json"
  done
}

deploy() {
  kind load docker-image devbox-ci:kind --name "$cluster"
  kubectl create namespace devbox
  kubectl apply -k tests/smoke/kind
  kubectl -n devbox rollout status deployment/devbox --timeout=5m
}

probe_vnc() {
  kubectl -n devbox exec -i deployment/devbox -- sh -c 'echo "nofile: $(ulimit -n)"; ps -eo pid,pcpu,stat,wchan:32,time,args | grep -E "[x]11vnc|[X]vfb"; python3 -' <<'PY' || true
import socket, time
start = time.time()
with socket.create_connection(('127.0.0.1', 5900), 5) as vnc:
    vnc.settimeout(90)
    print('greeting', vnc.recv(12), 'after', round(time.time() - start, 1), 's')
PY
}

dump_state() {
  probe_vnc
  kubectl -n devbox get pods -o wide || true
  kubectl -n devbox describe pods || true
  kubectl -n devbox logs deployment/devbox --tail=200 || true
}

cleanup() {
  local status=$?
  [ "$status" -eq 0 ] || dump_state
  [ -z "${forward_pid:-}" ] || kill "$forward_pid" 2>/dev/null || true
  exit "$status"
}

trap cleanup EXIT
install_profile
deploy
kubectl -n devbox port-forward deployment/devbox 17680:7680 >/dev/null &
forward_pid=$!
python tests/smoke/container_smoke.py --namespace devbox
