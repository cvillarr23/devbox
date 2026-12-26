#!/usr/bin/env bash
# Deploy the devbox-ci:kind image into a running kind cluster under config/seccomp-kubernetes.json
# and run the container smoke test against it. For throwaway clusters only.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../../.."
cluster="${KIND_CLUSTER:-devbox}"

# x11vnc walks every possible file descriptor at startup, so under a kind node's unlimited
# default it never answers. 1048576 is what a container gets from Docker.
limit_open_files() {
  local node
  for node in $(kind get nodes --name "$cluster"); do
    docker exec "$node" sh -c 'mkdir -p /etc/systemd/system/containerd.service.d &&
      printf "[Service]\nLimitNOFILE=1048576\n" >/etc/systemd/system/containerd.service.d/nofile.conf &&
      systemctl daemon-reload && systemctl restart containerd'
  done
  kubectl wait --for=condition=Ready nodes --all --timeout=2m
}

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

dump_state() {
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
limit_open_files
install_profile
deploy
kubectl -n devbox port-forward deployment/devbox 17680:7680 >/dev/null &
forward_pid=$!
python tests/smoke/container_smoke.py --namespace devbox
