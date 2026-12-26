#!/bin/sh
# Consistent backup and restore of devbox persistent volumes.
#
#   devbox-backup.sh k8s backup  [-n NAMESPACE] [-d DEPLOYMENT] [--argo-app APP] [--argo-parent APP] [-o DIR]
#   devbox-backup.sh k8s backup --live [-n NAMESPACE] [-d DEPLOYMENT] [-o DIR]
#   devbox-backup.sh k8s restore DIR [-n NAMESPACE] [-d DEPLOYMENT] [--argo-app APP] [--argo-parent APP]
#   devbox-backup.sh docker backup  [-c CONTAINER] [-o DIR]
#   devbox-backup.sh docker restore DIR [-c CONTAINER]
#
# Devbox is stopped while its volumes are copied, so Chrome, Git and session state are
# quiescent. One gzip tarball per volume plus SHA256SUMS lands in DIR (default
# ~/backups/devbox/<target>-<UTC timestamp>), readable only by you: archives hold agent
# logins, Git and SSH configuration and the devbox access token. Restore replaces each
# volume's contents with its archive. A backup that fails on any volume exits non-zero and
# removes DIR. An interrupted backup (Ctrl-C, SIGTERM, hang-up) does the same and starts devbox
# again; an interrupted restore leaves it stopped. See docs/operations/README.md.
#
# Run it once per Deployment (-d): in the two-pod layout the gateway and the workers each have
# their own volumes. Each backup directory records its Deployment in MANIFEST, and restore
# refuses a backup taken from a different one.
#
# --live (k8s only) archives a running Deployment without stopping it, so nothing restarts and
# no sessions end. The copy is crash-consistent, not quiescent: Git repositories survive it,
# but a file being written while it is read can be torn, and files created after the copy
# starts may be missing. MANIFEST labels the backup "mode=live", and restore says so.
set -eu

die() { echo "devbox-backup: $*" >&2; exit 1; }
# A hang-up, or Ctrl-C on `... 2>&1 | tee`, leaves no stderr to write to. Cleanup must go on.
log() { echo "devbox-backup: $*" >&2 || true; }

NAMESPACE=devbox-trial DEPLOYMENT=devbox ARGO_APP= ARGO_PARENT= CONTAINER=devbox OUT= HELPER=devbox-backup-helper
ARGO_NAMESPACE=${ARGO_NAMESPACE:-argocd}
LIVE= REPLICAS= ARGO_SYNC= ARGO_PARENT_SYNC= RESTORE_DIR= PARTIAL_RESTORE= INCOMPLETE_DIR=

# Archive a volume's entries, not "." itself: on rawfile PVCs the volume root (and lost+found)
# belongs to root, and restoring "." as UID 1000 would fail trying to reset its mode and times.
# The pipeline's status is tar's, so a failed find adds a name that doesn't exist to make tar fail.
PACK='{ find . -mindepth 1 -maxdepth 1 ! -name lost+found -print0 || printf "%s\0" ./find-failed; } |
  tar --null -T - --numeric-owner -czf -'
ARCHIVE='cd "$1" && '"$PACK"
# tar exits 1 when a file changes while it is read, which is expected on a live volume. It is
# handled here, inside the pod, because kubectl exec also exits 1 for its own errors.
ARCHIVE_LIVE='cd "$1" || exit 2
'"$PACK"'
rc=$?
[ "$rc" -eq 1 ] || exit "$rc"
echo "devbox-backup: $2 changed while it was copied; the archive is crash-consistent" >&2'
EXTRACT='cd "$1" && find . -mindepth 1 -maxdepth 1 ! -name lost+found -exec rm -rf {} + && tar --numeric-owner -xzf -'

parse_args() {
  while [ $# -gt 0 ]; do
    case "$1" in
      -n) NAMESPACE=$2; shift 2 ;;
      -d) DEPLOYMENT=$2; shift 2 ;;
      -c) CONTAINER=$2; shift 2 ;;
      -o) OUT=$2; shift 2 ;;
      --live) LIVE=1; shift ;;
      --argo-app) ARGO_APP=$2; shift 2 ;;
      --argo-parent) ARGO_PARENT=$2; shift 2 ;;
      -*) die "unknown option $1" ;;
      *) [ -z "$RESTORE_DIR" ] || die "unexpected argument $1"; RESTORE_DIR=$1; shift ;;
    esac
  done
}

new_backup_dir() {
  dir=${OUT:-$HOME/backups/devbox/$1-$(date -u +%Y%m%dT%H%M%SZ)}
  [ ! -e "$dir" ] || die "$dir already exists"
  mkdir -p "$dir"
  chmod 700 "$dir"
  echo "$dir"
}

# save_archive VOLUME COMMAND...: COMMAND writes the volume's archive to stdout. gzip -t
# catches a stream that was cut short although COMMAND exited 0.
save_archive() {
  volume=$1
  shift
  "$@" > "$dir/$volume.tar.gz" || die "archiving $volume failed (exit $?)"
  gzip -t "$dir/$volume.tar.gz" || die "archiving $volume failed: the archive is not complete"
}

# The checksums are written last, once every volume has its archive.
finish_backup() {
  (cd "$dir" && sha256sum -- MANIFEST *.tar.gz > SHA256SUMS)
  chmod 600 "$dir"/*
  INCOMPLETE_DIR=
  echo "$dir"
}

# Every cleanup starts with this, so a second Ctrl-C can't cut it short. PIPE is for a log
# reader that the first one ended.
shield_cleanup() { trap '' HUP INT TERM PIPE; }

# A directory left by a failed backup would pass for a backup.
remove_incomplete_backup() {
  [ -n "$INCOMPLETE_DIR" ] || return 0
  log "backup failed; removing $INCOMPLETE_DIR"
  rm -rf -- "$INCOMPLETE_DIR" || log "could not remove $INCOMPLETE_DIR; do not restore from it"
}

# Call directly, not in $(...), so the EXIT trap belongs to this shell.
start_backup() {
  dir=$(new_backup_dir "$1")
  INCOMPLETE_DIR=$dir
  trap 'shield_cleanup; remove_incomplete_backup' EXIT
  write_manifest "$2"
}

# MANIFEST names the Deployment (or container) a backup came from and whether it was live.
write_manifest() {
  mode=quiescent
  [ -z "$LIVE" ] || mode=live
  printf 'deployment=%s\nmode=%s\n' "$1" "$mode" > "$dir/MANIFEST"
}

# Backups made before MANIFEST existed have none; they restore as before.
check_manifest() {
  [ -f "$RESTORE_DIR/MANIFEST" ] || { log "no MANIFEST in $RESTORE_DIR; cannot check which Deployment it came from"; return 0; }
  from=$(sed -n 's/^deployment=//p' "$RESTORE_DIR/MANIFEST")
  [ "$from" = "$1" ] || die "$RESTORE_DIR is a backup of '$from', not '$1'; pass the matching -d"
  if [ "$(sed -n 's/^mode=//p' "$RESTORE_DIR/MANIFEST")" = live ]; then
    log "this is a live backup: it is crash-consistent, and files that were being written may be torn"
  fi
}

verify_checksums() {
  [ -f "$1/SHA256SUMS" ] || die "$1/SHA256SUMS missing"
  (cd "$1" && sha256sum --quiet -c SHA256SUMS) || die "checksum mismatch in $1"
}

# --- Kubernetes -------------------------------------------------------------

kube() { kubectl -n "$NAMESPACE" "$@"; }

deployment_pvcs() {
  kube get deployment "$DEPLOYMENT" -o jsonpath='{range .spec.template.spec.volumes[*]}{.persistentVolumeClaim.claimName}{"\n"}{end}' | sed '/^$/d'
}

deployment_selector() {
  kube get deployment "$DEPLOYMENT" -o go-template='{{range $k, $v := .spec.selector.matchLabels}}{{$k}}={{$v}},{{end}}' | sed 's/,$//'
}

# Argo CD self-heal would scale the deployment straight back up, so automated sync is
# paused for the copy and put back exactly as it was afterwards. An app-of-apps parent with
# self-heal re-applies the child Application's spec (and its automated sync) within a second,
# so --argo-parent pauses the parent first and restores it last.
argo_get_sync() { kubectl -n "$ARGO_NAMESPACE" get application "$1" -o jsonpath='{.spec.syncPolicy.automated}'; }

argo_patch_sync() { kubectl -n "$ARGO_NAMESPACE" patch application "$1" --type merge -p "{\"spec\":{\"syncPolicy\":{\"automated\":$2}}}" >/dev/null; }

pause_argo_sync() {
  if [ -n "$ARGO_PARENT" ]; then
    ARGO_PARENT_SYNC=$(argo_get_sync "$ARGO_PARENT")
    if [ -n "$ARGO_PARENT_SYNC" ]; then
      log "pausing automated sync of parent Argo CD application $ARGO_PARENT"
      argo_patch_sync "$ARGO_PARENT" null
    fi
  fi
  [ -n "$ARGO_APP" ] || return 0
  ARGO_SYNC=$(argo_get_sync "$ARGO_APP")
  [ -n "$ARGO_SYNC" ] || return 0
  log "pausing automated sync of Argo CD application $ARGO_APP"
  argo_patch_sync "$ARGO_APP" null
}

resume_argo_sync() {
  if [ -n "$ARGO_SYNC" ]; then
    log "restoring automated sync of Argo CD application $ARGO_APP"
    argo_patch_sync "$ARGO_APP" "$ARGO_SYNC"
  fi
  if [ -n "$ARGO_PARENT_SYNC" ]; then
    log "restoring automated sync of parent Argo CD application $ARGO_PARENT"
    argo_patch_sync "$ARGO_PARENT" "$ARGO_PARENT_SYNC"
  fi
}

refuse_unpaused_argo() {
  tracked=$(kube get deployment "$DEPLOYMENT" -o jsonpath='{.metadata.annotations.argocd\.argoproj\.io/tracking-id}')
  [ -z "$tracked" ] || [ -n "$ARGO_APP" ] || die "deployment is managed by Argo CD; pass --argo-app ${tracked%%:*} so self-heal doesn't restart it mid-copy"
}

stop_deployment() {
  REPLICAS=$(kube get deployment "$DEPLOYMENT" -o jsonpath='{.spec.replicas}')
  log "scaling $NAMESPACE/$DEPLOYMENT from $REPLICAS to 0"
  kube scale deployment "$DEPLOYMENT" --replicas=0 >/dev/null
  kube wait --for=delete pod -l "$(deployment_selector)" --timeout=120s >/dev/null 2>&1 || true
  [ -z "$(kube get pod -l "$(deployment_selector)" -o name)" ] || die "devbox pods are still running"
}

start_deployment() {
  [ -n "$REPLICAS" ] || return 0
  log "scaling $NAMESPACE/$DEPLOYMENT back to $REPLICAS"
  kube scale deployment "$DEPLOYMENT" --replicas="$REPLICAS" >/dev/null
  kube rollout status deployment "$DEPLOYMENT" --timeout=300s >/dev/null || log "rollout not ready yet; check kubectl -n $NAMESPACE get pods"
}

helper_volumes() {
  sep=
  for pvc in $1; do
    printf '%s{"name":"%s","persistentVolumeClaim":{"claimName":"%s"}}' "$sep" "$pvc" "$pvc"
    sep=,
  done
}

helper_mounts() {
  sep=
  for pvc in $1; do
    printf '%s{"name":"%s","mountPath":"/pvc/%s"}' "$sep" "$pvc" "$pvc"
    sep=,
  done
}

# The helper runs the deployment's own image as UID/GID 1000 so restored files keep the
# ownership devbox expects. The rawfile PVs are node-local; the scheduler places it there.
start_helper() {
  image=$(kube get deployment "$DEPLOYMENT" -o jsonpath='{.spec.template.spec.containers[0].image}')
  kube delete pod "$HELPER" --ignore-not-found --wait >/dev/null
  kube apply -f - >/dev/null <<EOF
{"apiVersion":"v1","kind":"Pod","metadata":{"name":"$HELPER","labels":{"app.kubernetes.io/name":"devbox-backup"}},
 "spec":{"restartPolicy":"Never","automountServiceAccountToken":false,
  "securityContext":{"runAsUser":1000,"runAsGroup":1000,"fsGroup":1000,"runAsNonRoot":true,"seccompProfile":{"type":"RuntimeDefault"}},
  "containers":[{"name":"helper","image":"$image","command":["sleep","3600"],
   "securityContext":{"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]}},
   "volumeMounts":[$(helper_mounts "$1")]}],
  "volumes":[$(helper_volumes "$1")]}}
EOF
  kube wait --for=condition=Ready pod/"$HELPER" --timeout=180s >/dev/null
}

stop_helper() { kube delete pod "$HELPER" --ignore-not-found --wait=false >/dev/null 2>&1 || true; }

k8s_cleanup() {
  shield_cleanup
  remove_incomplete_backup
  stop_helper
  if [ -n "$PARTIAL_RESTORE" ]; then
    _report_partial_restore
    return
  fi
  start_deployment
  resume_argo_sync
}

# Leave devbox stopped (and Argo CD paused, or self-heal would start it) rather than run it
# on volumes that hold only part of the backup.
_report_partial_restore() {
  log "restore did not finish; $NAMESPACE/$DEPLOYMENT stays at 0 replicas on partly restored volumes"
  log "rerun the restore, then: kubectl -n $NAMESPACE scale deployment $DEPLOYMENT --replicas=$REPLICAS"
  [ -z "$ARGO_SYNC" ] || log "and restore Argo CD sync: kubectl -n $ARGO_NAMESPACE patch application $ARGO_APP --type merge -p '{\"spec\":{\"syncPolicy\":{\"automated\":$ARGO_SYNC}}}'"
  [ -z "$ARGO_PARENT_SYNC" ] || log "and for the parent: kubectl -n $ARGO_NAMESPACE patch application $ARGO_PARENT --type merge -p '{\"spec\":{\"syncPolicy\":{\"automated\":$ARGO_PARENT_SYNC}}}'"
}

# Archive each PVC from inside the running pod, at the path the Deployment mounts it.
k8s_backup_live() {
  [ -z "$ARGO_APP$ARGO_PARENT" ] || die "--live doesn't stop anything, so --argo-app and --argo-parent don't apply"
  pod=$(kube get pod -l "$(deployment_selector)" --field-selector=status.phase=Running -o jsonpath='{.items[0].metadata.name}')
  [ -n "$pod" ] || die "no running pod for $DEPLOYMENT"
  container=$(kube get deployment "$DEPLOYMENT" -o jsonpath='{.spec.template.spec.containers[0].name}')
  start_backup "$NAMESPACE" "$DEPLOYMENT"
  mounts=$(kube get deployment "$DEPLOYMENT" -o jsonpath='{range .spec.template.spec.containers[0].volumeMounts[*]}{.name}={.mountPath}{"\n"}{end}')
  vols=$(kube get deployment "$DEPLOYMENT" -o jsonpath='{range .spec.template.spec.volumes[*]}{.name}={.persistentVolumeClaim.claimName}{"\n"}{end}')
  for entry in $vols; do
    pvc=${entry#*=}
    [ -n "$pvc" ] || continue
    path=$(printf '%s\n' "$mounts" | sed -n "s|^${entry%%=*}=||p" | head -n 1)
    [ -n "$path" ] || die "$DEPLOYMENT doesn't mount PVC $pvc in its first container"
    log "archiving PVC $pvc live from $pod:$path"
    save_archive "$pvc" kube exec "$pod" -c "$container" -- sh -c "$ARCHIVE_LIVE" sh "$path" "$pvc"
  done
  finish_backup
}

k8s_backup() {
  [ -z "$LIVE" ] || { k8s_backup_live; return; }
  start_backup "$NAMESPACE" "$DEPLOYMENT"
  pvcs=$(deployment_pvcs)
  refuse_unpaused_argo
  trap k8s_cleanup EXIT
  pause_argo_sync
  stop_deployment
  start_helper "$pvcs"
  for pvc in $pvcs; do
    log "archiving PVC $pvc"
    save_archive "$pvc" kube exec "$HELPER" -- sh -c "$ARCHIVE" sh "/pvc/$pvc"
  done
  finish_backup
}

k8s_restore() {
  [ -n "$RESTORE_DIR" ] || die "restore needs a backup directory"
  [ -z "$LIVE" ] || die "--live applies to backup only"
  verify_checksums "$RESTORE_DIR"
  check_manifest "$DEPLOYMENT"
  pvcs=$(deployment_pvcs)
  for pvc in $pvcs; do [ -f "$RESTORE_DIR/$pvc.tar.gz" ] || die "no archive for PVC $pvc"; done
  refuse_unpaused_argo
  trap k8s_cleanup EXIT
  pause_argo_sync
  stop_deployment
  start_helper "$pvcs"
  PARTIAL_RESTORE=1
  for pvc in $pvcs; do
    log "restoring PVC $pvc"
    kube exec -i "$HELPER" -- sh -c "$EXTRACT" sh "/pvc/$pvc" < "$RESTORE_DIR/$pvc.tar.gz"
  done
  PARTIAL_RESTORE=
}

# --- Docker -----------------------------------------------------------------

container_volumes() {
  docker inspect -f '{{range .Mounts}}{{if eq .Type "volume"}}{{.Name}}{{"\n"}}{{end}}{{end}}' "$CONTAINER" | sed '/^$/d'
}

volume_tool() {
  image=$(docker inspect -f '{{.Config.Image}}' "$CONTAINER")
  vol=$1; shift
  docker run --rm -i --user 1000:1000 --network none -v "$vol:/v" --entrypoint sh "$image" -c "$1" sh /v
}

docker_cleanup() {
  shield_cleanup
  remove_incomplete_backup
  if [ -n "$PARTIAL_RESTORE" ]; then
    log "restore did not finish; $CONTAINER stays stopped on partly restored volumes. Rerun the restore."
    return
  fi
  _finish_stopping
  docker start "$CONTAINER" >/dev/null && log "started $CONTAINER"
}

# The daemon goes on with an interrupted stop, which could land after the start. Stopping
# again waits for it.
_finish_stopping() { docker stop "$CONTAINER" >/dev/null 2>&1 || true; }

docker_backup() {
  [ -z "$LIVE" ] || die "--live is for k8s only"
  start_backup "$CONTAINER" "$CONTAINER"
  vols=$(container_volumes)
  log "stopping $CONTAINER"
  trap docker_cleanup EXIT
  docker stop "$CONTAINER" >/dev/null
  for vol in $vols; do
    log "archiving volume $vol"
    save_archive "$vol" volume_tool "$vol" "$ARCHIVE"
  done
  finish_backup
}

docker_restore() {
  [ -n "$RESTORE_DIR" ] || die "restore needs a backup directory"
  verify_checksums "$RESTORE_DIR"
  check_manifest "$CONTAINER"
  vols=$(container_volumes)
  for vol in $vols; do [ -f "$RESTORE_DIR/$vol.tar.gz" ] || die "no archive for volume $vol"; done
  log "stopping $CONTAINER"
  trap docker_cleanup EXIT
  docker stop "$CONTAINER" >/dev/null
  PARTIAL_RESTORE=1
  for vol in $vols; do
    log "restoring volume $vol"
    volume_tool "$vol" "$EXTRACT" < "$RESTORE_DIR/$vol.tar.gz"
  done
  PARTIAL_RESTORE=
}

[ $# -ge 2 ] || die "usage: $0 k8s|docker backup|restore [DIR] [options]"
target=$1 action=$2
shift 2
parse_args "$@"
umask 077
# dash skips the EXIT trap when a signal ends the script, so turn each signal into an exit.
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
case "$target $action" in
  "k8s backup") k8s_backup ;;
  "k8s restore") k8s_restore ;;
  "docker backup") docker_backup ;;
  "docker restore") docker_restore ;;
  *) die "unknown command: $target $action" ;;
esac
