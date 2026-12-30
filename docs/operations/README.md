# Operations: storage, backup, restore and upgrades

## What persists

| Data | Docker | Kubernetes |
|---|---|---|
| Home: shell config, agent logins and settings, Git/SSH config, Chrome profile | `devbox-home` volume at `/home/devbox` | `devbox` PVC, `/data/home` |
| State: sessions, notes, metadata, `access-token` | `devbox-state` volume at `/data` | `devbox` PVC, `/data/state` |
| Projects | `DEVBOX_PROJECTS` bind mount at `/workspace` | `devbox-workspace` PVC at `/workspace` |

Running processes don't persist: terminals, agents, Chrome and port forwards end when the container or pod is replaced. On startup devbox restores local sessions (see below); a session that is still stopped, such as a remote-target one, is reconnected by opening `/view/<name>`, which reconnects automatically and resumes the agent's last conversation (once per page load, and again when the tab becomes visible, unless an attempt failed in the last 30s), or by pressing **Reconnect** on the dashboard card or the view toolbar. The "Reconnect and resume the agent automatically when opened" toggle in the view's settings widget turns the automatic part off per browser. Reconnect starts a fresh terminal from the default layout. It never replays shell commands: devbox doesn't let Zellij serialize sessions, and it deletes any copy of an exited session left in `~/.cache/zellij`, so it can't be resurrected. `tests/smoke/replacement_check.py` checks this.

What survives is files: notes, worktrees, and `sessions/<name>/resume.json`, which the agent hooks or the Pi extension keep up to date with the last Claude, Codex or Pi conversation (session id, model, permission mode or Pi thinking level, cwd). When the server starts it recreates every local session that was connected before the restart, with no click or open page needed; remote-target (SSH, kubernetes) sessions that were connected are reattached too: the target's helper recreates each session's zellij detached with the same resume layout (an `ensure-session` operation; a zellij that is still running is kept as it is), so every agent comes back without anyone opening the page, and the viewer's attach just joins it. A target whose helper predates that operation keeps the old behaviour, where the first viewer's attach creates the zellij. An unreachable target stays disconnected with a `restore_status` and is retried in the background (5 retries over about 10 minutes) before it is left for a manual Reconnect; this never delays local sessions. The same retry runs while the server is up: if a remote session's connection fails (for example the workers pod was restarted or evicted), the session is marked disconnected and reattached automatically, unless you end it or reconnect it successfully by hand; a failed reconnect leaves the automatic retries running. For a session with a resume record, the main pane runs `claude --resume <id> --model … --permission-mode …`, `codex resume <id>` or `pi --extension <path> --session <id> --model … --thinking …` straight away. `--resume` only reopens the conversation and sends no prompt, and the initial prompt is never replayed. The pane gets the permission mode the conversation was last seen in, except `bypassPermissions`, which a restart never turns back on. A mode switched after the last report from the agent's hooks isn't known. Pi has no permission mode; resume keeps its managed extension, model and thinking level. If the resume fails (expired or missing conversation) the pane drops to a shell with a hint (`claude --resume` with no id opens the picker). With no record, a session comes back with the plain default layout. Reconnect does the same for one session by hand. The dashboard card shows "Resume" for a stopped session that has a record. For a spawned session only the spawned agent is remembered; otherwise the last agent to report wins.

To keep sessions running across devbox restarts on Kubernetes, run the [two-pod layout](#two-pod-deployment-kubernetes): a gateway and a separate workers pod. The rationale is in [Design: a separate session runtime](../design/session-runtime.md).

### Worker mode

The same image can run as a headless **workers** pod: run `/opt/devbox/bin/worker-entrypoint` under `tini`, which reaps the processes that sessions leave behind. With Docker, set the container command to the script; the image's `tini` entrypoint stays. In Kubernetes, `command` replaces that entrypoint, so set `command: [/usr/bin/tini, --, /opt/devbox/bin/worker-entrypoint]`. The script prepares the home directory, installs the remote helper from the image into `~/.local/share/devbox` (the same install a gateway's bootstrap performs), then idles. It starts no HTTP server, ttyd or Chrome. A gateway runs sessions in it through a `kubernetes` environment.

Stopping the pod ends it at once: `tini` passes SIGTERM to the idle process and exits, and the kernel then kills the session processes. They get no signal first, so let agents finish or save their work before you replace the pod.

Use `/opt/devbox/bin/worker-ready` as the exec readiness probe. It succeeds once `zellij` and `python3` are on `PATH` and the helper is installed.

The image's managed agent hooks and the helper's user hooks both run in this pod. Pi's managed extension is loaded with `--extension` from the helper bundle and writes the same pane records through the helper's bridge; nothing is written into `~/.pi`. They all write to the same `DEVBOX_STATE_DIR`, so each pane keeps a single agent record. The default image already sets it to `/data`; set it explicitly on the pod to keep that path on the pod's volume.

If a session's working directory was deleted (for example its worktree was removed after a merge), attaching starts in the nearest existing parent directory, else `$HOME`, and prints a one-line notice; the session list marks such local sessions with `cwd_missing: true`.

## Sizing

Home and state are small: tens of MB, plus Chrome profiles and agent homes. Projects grow with every clone and worktree. Projects get their own 40Gi `devbox-workspace` volume, so a full workspace can't break logins or session state. Projects and home are also backed up as separate archives.

Some storage classes can't expand a volume in place. To grow a volume on one of them:

1. Back up.
2. Scale to 0.
3. Delete the PVC.
4. Raise the size in the overlay and sync.
5. Restore.

Some node-local provisioners also count the full requested size of every volume as reserved. They refuse new volumes (`ResourceExhausted: Not enough disk space`, PVC stays Pending) once the requests outgrow the node's free space, even when the disk itself has room.

## Ownership, storage and credentials

- Devbox runs as UID/GID 1000 with `fsGroup: 1000`. Every mounted volume must be writable by 1000. Restores keep numeric ownership.
- PVCs are `ReadWriteOnce`, and the Deployment uses `Recreate`, so only one pod writes at a time.
- With a node-local storage class whose reclaim policy is `Delete`, deleting the PVC deletes the data, and so does pruning it from Argo CD, renaming the Application or namespace, or removing the resource from kustomize. Take a backup before any of these.
- Backups contain credentials: agent OAuth logins, Git and SSH configuration, kubeconfigs, any dotfiles in the home, and the devbox access token. The script writes them to a mode 0700 directory with mode 0600 files. Keep them out of Git. Encrypt them before they leave the host (for example restic). Delete old ones you don't need.
- Restoring a backup restores its `access-token`, so the token from the backup is valid again. To rotate the token, delete `<state>/access-token` and restart.
- Mounted Secrets (SSH keys, kubeconfig) aren't on the volumes. They are restored from their own source of truth, such as OpenBao or External Secrets.

## Moving sessions between environments

`devbox migrate-sessions --to ENV|local [--dry-run] [--force] [SESSION...]` repoints sessions at a named environment, or back to `local`. It edits `runtime.json` in the state directory, so run it on the devbox host while devbox is stopped. It keeps each session's name, port and working directory and marks it for restore, so the next start reattaches it, or recreates it and resumes the conversation.

- With no `SESSION` arguments it moves every session that isn't already in the target. Running it again changes nothing.
- It prints the plan first. `--dry-run` stops there and writes nothing.
- Before changing anything it copies `runtime.json` to `runtime.json.<timestamp>.bak` beside it.
- It refuses when the target environment is unknown, when it is unreachable (`--force` overrides this), and whenever a devbox server is running, which `--force` does not override: stop devbox first. A running server is detected through its control socket (`DEVBOX_SOCKET`); the connection state stored in `runtime.json` is only shown in the plan, since it still reads `connected` after a crash.
- Only the session list moves. Conversation history and projects stay on the volumes they were on, so the target must see the same home and workspace for sessions to resume.

## Backup and restore

`scripts/devbox-backup.sh` stops devbox and archives every volume it mounts. It writes one `<volume>.tar.gz` per volume plus `SHA256SUMS`, then starts devbox again, even if the copy fails or you interrupt it (Ctrl-C, SIGTERM or a hang-up). An interrupted backup also removes its directory. An interrupted restore leaves devbox stopped and logs how to go on. Once cleanup has begun, the script ignores further interrupts until it is done. If any volume fails, the script exits non-zero, names the volume and removes the backup directory, so only a finished backup is left behind. Each backup directory also holds a `MANIFEST` that records the Deployment (or container) it came from; restore refuses a backup taken from a different one, and restores older backups that have no `MANIFEST` without that check. Stopping devbox makes the copy consistent: Chrome, Git and the JSON state files are quiescent. Expect about a minute of downtime and a Reconnect afterwards.

### Kubernetes

```sh
scripts/devbox-backup.sh k8s backup -n devbox --argo-app devbox
# -> ~/backups/devbox/devbox-<UTC timestamp>/{devbox,devbox-workspace}.tar.gz, SHA256SUMS
scripts/devbox-backup.sh k8s restore ~/backups/devbox/devbox-<timestamp> -n devbox --argo-app devbox
```

- The script reads the PVC names and the image from the Deployment. It copies through a short-lived `devbox-backup-helper` pod that runs that image as UID 1000 and mounts each PVC at `/pvc/<name>`.
- Restore first checks the checksums and that every mounted PVC has an archive. It then empties each volume (keeping `lost+found`) and unpacks the archive.
- Restore into a new PVC: create it with the same name, then run restore.
- `--argo-app` is required for a Deployment that Argo CD manages. Without it, self-heal would scale devbox back up in the middle of the copy. The script pauses the Application's automated sync, then puts the original policy back on exit. Set `ARGO_NAMESPACE` if Argo CD doesn't run in `argocd`.
- `--argo-parent APP` is also needed when the Application has an app-of-apps parent with self-heal. The parent re-applies the child Application's spec, including its automated sync, about a second after the script pauses it, so self-heal still scales devbox back up and the script fails with "devbox pods are still running". With `--argo-parent`, the script pauses the parent first, then the app, and restores the app, then the parent, on exit, also on failure. For example: `--argo-app devbox --argo-parent root-app`.
- `--live` archives a running Deployment without stopping it. See [Live backup](#live-backup).

### Live backup

`k8s backup --live` leaves the Deployment running. It runs `tar` inside the running pod, at the paths the Deployment mounts each PVC, so nothing is scaled, restarted or created, and `--argo-app` and `--argo-parent` don't apply. The backup's `MANIFEST` says `mode=live`, and restore prints a reminder when it unpacks one.

The copy is crash-consistent, not quiescent:

- A file written while it is read can be torn, for example a half-written JSON state file or a database. The script warns about the change and keeps the archive. A refused or failed `kubectl exec` still fails the backup.
- Files created after the copy starts may be missing.
- Git repositories survive it, but uncommitted work in a file that was changing may not.
- Open agent conversations and other running processes are not captured. Only files are.

Use it for routine workspace and home snapshots. Use the stopped backup before an upgrade or a restart you plan, when you need a copy you can fully rely on. Restoring any backup stops the Deployment, as before.

### Docker

```sh
scripts/devbox-backup.sh docker backup -c devbox-devbox-1
scripts/devbox-backup.sh docker restore ~/backups/devbox/devbox-devbox-1-<timestamp> -c devbox-devbox-1
```

The script archives every named volume the container mounts. The `DEVBOX_PROJECTS` bind mount is a host directory, so back it up with your host tooling.

### Schedule

Take a backup before every upgrade, and on a schedule. Copy backups off the host, encrypted.

## Two-pod deployment (Kubernetes)

The default `deploy/kubernetes` is one pod. The optional two-pod layout splits it:

- The **gateway** (the `devbox` Deployment) serves the web UI and the API, and runs Chrome. Replacing it does not end sessions.
- The **workers** pod (the `devbox-workers` Deployment) runs the sessions: zellij, agents, shells, jobs and port forwards. It runs no server.

The gateway reaches the workers pod with `kubectl exec` through its own ServiceAccount. After a gateway restart it reattaches every session that was connected. Replacing the workers pod ends the sessions, and they come back as after a single-pod restart (restored, conversation resumed).

An agent on the workers pod reaches the gateway for `devbox spawn`, `kill`, `open`, `forward`, `msg` and `notes` through a request queue the gateway polls. A call made while the gateway restarts (typically 20 to 30 seconds) waits for it instead of failing: the client prints `devbox: waiting for devbox gateway…` after 5 seconds and waits up to 2 minutes, then reports that the control connection is offline. Set `DEVBOX_RELAY_WAIT` (seconds) in the workers' environment to change the wait. The gateway's readiness probe runs every 2 seconds and its termination grace period is 15 seconds, so the Service routes to a new gateway soon after it starts.

### What the layout adds

`deploy/kubernetes-workers` is a ready overlay: the base plus the component in `deploy/kubernetes/components/workers`. The base is unchanged and renders the same with or without them.

| Resource | Purpose |
|---|---|
| `devbox-workers` Deployment | Runs `/opt/devbox/bin/worker-entrypoint` under `tini`, with `/opt/devbox/bin/worker-ready` as the readiness probe. It mounts the `devbox` PVC (home and the helper's state, `DEVBOX_STATE_DIR=/data/state`) and the `devbox-workspace` PVC. |
| `devbox-gateway` PVC (5Gi) | The gateway's own `/data`: session list, notes, access token, Chrome profile. The gateway no longer mounts `devbox` or `devbox-workspace`. |
| `devbox` ServiceAccount, `devbox-exec` Role and RoleBinding | Lets the gateway `get` and `list` pods and `create` `pods/exec`, in the overlay's namespace and nothing else. The gateway pod mounts its token. |
| `DEVBOX_DEFAULT_ENVIRONMENT=workers` on the gateway | Dashboard sessions and top-level `devbox spawn` start in the workers pod. The gateway has no `/workspace`, so `local` sessions there are for maintenance shells only. |
| `devbox-environments` ConfigMap | Replaced by one with a `workers` environment: `type: kubernetes`, no `context` (the gateway uses its ServiceAccount), `selector: app=devbox-workers`, `container: workers`, `auto_bootstrap: true`. |

The workers pod mounts no kubeconfig, SSH keys or other credentials. Add the ones your agents need to it with an overlay patch.

The `workers` environment names the namespace `devbox`. Change it in a copy of `environments.yaml` if you deploy elsewhere, and keep it equal to the namespace the Role is created in.

### Deploy

Build and review the result, then apply it:

```sh
kubectl kustomize deploy/kubernetes-workers | less
kubectl -n devbox apply -k deploy/kubernetes-workers
```

To use the layout from your own overlay, list `deploy/kubernetes` as a resource and `deploy/kubernetes/components/workers` as a component, and set the `images` entries for both `ghcr.io/cvillarr23/devbox` (the gateway) and `devbox-workers` (renamed with `newName: ghcr.io/cvillarr23/devbox`) as `deploy/kubernetes-workers/kustomization.yaml` does.

To validate against a cluster without changing it, use a server-side dry run: `kubectl kustomize deploy/kubernetes-workers | kubectl -n devbox apply --dry-run=server -f -`.

Sessions use the workers pod when their environment is `workers`. Sessions you create default to it, and children inherit their parent's environment. `local` is still selectable and runs a shell inside the gateway, for maintenance.

Moving an existing single-pod deployment to this layout replaces the pod, so take a backup first. The `devbox` and `devbox-workspace` volumes move to the workers pod unchanged. The gateway starts with the new, empty `devbox-gateway` volume, so copy `/data/state` and the Chrome profile (`/data/home/.config/devbox-chrome`) from the `devbox` volume into it before the first start if you want to keep notes, the session list and the access token.

### Upgrade

Both Deployments run the image pinned in the manifests, and the release tag sets both pins (see [Selecting image versions](#selecting-image-versions)): the gateway's `newTag` in `deploy/kubernetes/kustomization.yaml` and the workers' under `devbox-workers` in `deploy/kubernetes-workers/kustomization.yaml`. They can differ:

- **Gateway only (the common case).** Change the gateway's image and leave the workers pod alone. The gateway pod is replaced, and sessions keep running. The gateway reinstalls its remote helper in the workers pod when the versions differ, and reattaches each session, retrying for about 10 minutes if the workers pod is unreachable. To keep the workers on their current tag, don't move the workers' `newTag` when you move the gateway's.
- **Workers.** Change the workers image when the tools in it need to update (agent CLIs, `zellij`, base image). The workers pod is replaced and every session ends, so announce it and back up first (see below). The gateway stays up, shows the sessions as disconnected, and reattaches them once the pod is ready, with each conversation resumed. This includes a new Zellij version: no old Zellij server is left to attach to, and the gateway can run a different version from the workers.

Wait for the rollout of the Deployment you changed (`kubectl -n devbox rollout status deploy/devbox` or `deploy/devbox-workers`), then check that your sessions are connected.

### Backup

`scripts/devbox-backup.sh` backs up one Deployment's volumes per run, chosen with `-d`:

```sh
# gateway state: the gateway is down for about a minute, sessions keep running
scripts/devbox-backup.sh k8s backup -n devbox -d devbox
# home and projects: stops the workers pod, which ends the sessions
scripts/devbox-backup.sh k8s backup -n devbox -d devbox-workers
```

Run the gateway backup on a schedule. Run the workers backup before each planned workers restart, such as a workers upgrade. Restore passes the same `-d`: `scripts/devbox-backup.sh k8s restore DIR -n devbox -d devbox-workers`. A backup records its Deployment, so restoring a gateway backup with `-d devbox-workers` (or the reverse) stops with an error before anything is touched.

Between workers upgrades, `--live` archives the workers volumes without ending any session:

```sh
scripts/devbox-backup.sh k8s backup --live -n devbox -d devbox-workers
```

### Roll back

- **Gateway only:** set the gateway's image back to the previous tag. Sessions keep running, and the older gateway reattaches them.
- **Workers:** set the workers image back to the previous tag. The pod is replaced, and the sessions are restored as in an upgrade. The `devbox` volume carries home and state across the change.
- **Back to one pod:** back up both Deployments, then apply `deploy/kubernetes`. The single pod mounts `devbox` and `devbox-workspace` again, restores local sessions and resumes their conversations. Copy the gateway's state from `devbox-gateway` into `/data/state` on the `devbox` volume first if you want its notes and session list. Nothing in home or the projects moved.

## Selecting image versions

Each devbox release is a Git tag `vX.Y.Z`. At that tag, `deploy/kubernetes/kustomization.yaml` (`images: newTag`) and `compose.yaml` (`image:`) pin the same image `ghcr.io/cvillarr23/devbox:X.Y.Z`; the workers component pins it in `deploy/kubernetes-workers/kustomization.yaml`. CI checks that the base and the two-pod layout both render that image, with `tests/smoke/manifest_check.py`.

- **GitOps (Argo CD):** the Application's `spec.source.targetRevision` names a devbox tag, for example `v0.1.7`. Upgrading means changing it to the new tag. Rolling back means reverting that commit, which goes back to the previous tag, and therefore to both the previous image and the previous manifests. Don't point the Application at a branch or `main`. Don't let Image Updater bump the image separately from the manifests.
- **Docker:** check out the release tag (or edit `image:` in `compose.yaml`), then run `docker compose pull && docker compose up -d`. To roll back, check out the previous tag and repeat.

The volumes keep working across upgrades and rollbacks between releases. A release that changes the volume layout says so in its notes, together with the move step.

Every upgrade or rollback replaces the pod (`Recreate`):

1. Back up.
2. Change the tag.
3. Wait for the rollout.
4. Check notes, projects and the Chrome profile.
5. Reconnect the sessions you need.

## Releasing

Every PR merged to `main` is released on its own, by `.github/workflows/release.yaml`. It starts when "Test and publish" passes on the merge commit (the macOS workflow is not waited for) and runs one release at a time:

1. **Bump.** Every PR merged since the last `v*` tag counts. Its label picks its bump, and every ready PR needs exactly one label — the "Release label" check fails when it is missing, when there is more than one, or when it is an unknown `release:*` label:

   | Change | Label |
   |---|---|
   | A new feature, setting, command, or API route or field that a user can see | `release:minor` |
   | A bug fix, a speed-up, or an internal change that ships | `release:patch` |
   | Breaks an existing config, command or API | `release:minor` while the version is 0.x, and the PR says what breaks and what to do. `release:major` from 1.0 |
   | Only docs, tests, CI, or `desktop/` | `release:skip` |

   A PR that does several of these takes the highest. A PR that changes `desktop/` and also something that ships with the gateway (`app/`, `plugins/`, the image) is judged by the second part. The bump a label gives is `release:major` 1.0.0, `release:minor` 0.4.0 (from 0.3.x), `release:patch` 0.3.2 (from 0.3.1), and `release:skip` none. The highest bump wins. If every PR is `release:skip`, there is no release; the next unskipped PR's release lists them too. A commit pushed without a PR, or a merge that got past the check without a label, counts as a patch. A draft PR without a label passes with a warning.
2. **Release commit.** `scripts/release-ci.sh` bumps the pins (`compose.yaml`, `compose.work.yaml`, `deploy/kubernetes/deployment.yaml`, both `kustomization.yaml`, the plugin manifest version and `DEVBOX_VERSION` in `scripts/install-macos.sh`) in a commit "Release vX.Y.Z" pushed straight to `main`. If `main` moved on meanwhile, the run stops, and the newer commit's run releases both.
3. **Image**, built and smoke-tested from the release commit by `.github/workflows/image.yaml` and pushed as `ghcr.io/cvillarr23/devbox:X.Y.Z`.
4. **Tag** `vX.Y.Z`, only once its image exists: devbox-dev follows tags.
5. **Draft release** with notes: the PRs since the previous tag.
6. **Signed assets**, see below, attached to the draft.
7. **Published release.** The update checker and the native auto-update only see published releases, so they never see one without its image and assets.

The workflow runs on the repository's `GITHUB_TOKEN`, whose pushes start no other workflow. So the release commit starts no new release, and the workflow calls the image build and the assets itself instead of leaving them to the tag push. If a step fails, open the run and use **Re-run failed jobs**: the steps before it are kept. A re-run uses the workflow files of the failed run, so when the fix is a change to them, merge it instead: a release whose "Release vX.Y.Z" commit reached `main` but was never tagged is finished by the next run (or by running the Release workflow from the Actions tab) before anything newer is released. Expect a release about 20 minutes after the merge.

A run started by hand from the Actions tab has two guards, both in the `plan` job, before anything is pushed. It must run from `main`: a run on any other branch or tag fails. And a new release needs a successful "Test and publish" push run on `main` for the commit it releases; if that run is still going or failed, `plan` fails. Finishing an unfinished release needs no new CI run.

`scripts/release.sh VERSION [--dry-run]` is the manual path, for an emergency or when the workflow is broken: it opens the pin bump PR, waits for its CI (but not the macOS or kind workflows), squash-merges it, creates the `vVERSION` tag on the merge commit and creates the GitHub release. The release body is a one-line summary plus the commit subjects since the previous tag. The pushed tag makes CI publish the `VERSION` image. It refuses unless you are on a clean `main` equal to `origin/main` whose CI run succeeded, VERSION is newer than the current pin, and the tag does not exist. It needs `gh` logged in with push and merge rights. `--dry-run` runs the same checks and prints the pin diff, PR body and release notes without changing anything. The script ends by printing the release gate below; the PR body carries it as a checklist. Both paths need the pins to match the last tag: the automatic one refuses otherwise.

A release made by hand starts `.github/workflows/release-assets.yaml` when it is published; the automatic one calls it for its draft. It builds `devbox-VERSION.tar.gz` and `SHA256SUMS` with `scripts/release-assets.sh`, signs `SHA256SUMS` with minisign into `SHA256SUMS.minisig`, checks that signature against the public key pinned in `scripts/install-macos.sh`, and uploads all three to the release. `release.sh` waits for them and fails if they don't appear; re-run the workflow for the tag from the Actions tab (it takes a `tag` input). The native installer refuses a release whose signature or checksum doesn't match, and its auto-update never installs one without them.

With a release on every merge, a Mac sees new versions often. **Later** on the dashboard's update banner keeps newer patches of the same minor quiet for a week; a new minor shows at once. In `updates.mode = auto` each release waits for a safe moment (no agent working or waiting, nobody typing, inside `updates.window`), and a release that failed to install is not retried, though the next one is.

The signing key is an Ed25519 minisign key with no password. The private key is the `MINISIGN_SECRET_KEY` Actions secret, with a backup in OpenBao at `secret/devbox/release-signing` (`minisign_secret_key`, `minisign_public_key`). To recover the secret, run `bao kv get -mount=secret -field=minisign_secret_key devbox/release-signing | gh secret set MINISIGN_SECRET_KEY`. To rotate it:

1. Run `minisign -G -E -W -p devbox-release.pub -s devbox-release.key`. Omit `-E` on minisign 0.11, which only makes Ed25519 keys.
2. Replace `MINISIGN_PUBKEY` in `scripts/install-macos.sh` and the key in `docs/install/macos-native.md`, and cut a release still signed with the old key.
3. Then set the new private key as the secret and in OpenBao, and delete the local copy.

An auto-update runs the installed release's installer, which trusts only the key it pins. The release in step 2 carries the new key to every install while they still trust the old one. If the old key is lost or leaked, installs have to be upgraded by hand once, with an installer that pins the new key.

## Releasing the desktop app

[Devbox Desktop](../../desktop/README.md) has versions and releases of its own, and only by hand:

1. Set the new version in `desktop/Cargo.toml`, run `cargo update --workspace` in `desktop/` for `Cargo.lock`, and merge that (`release:skip`).
2. Tag the merged commit: `git tag desktop-vX.Y.Z origin/main && git push origin desktop-vX.Y.Z`. **The tag publishes:** nothing asks again.

`.github/workflows/desktop-release.yaml` refuses a tag that isn't the version in `desktop/Cargo.toml` or isn't on `main`. It builds the packages, installs and opens each of them on a clean Ubuntu, Arch or macOS, and only then publishes the same files with `SHA256SUMS`. If a step fails, use **Re-run failed jobs**; nothing is public before the last step. A pull request that changes the packaging runs everything but the publishing, and so does a run started by hand. The pictures of the window are in the run's artifacts.

A desktop release is never GitHub's "latest" one, because gateways read `releases/latest` for their updates. The workflow checks that at the end. If it fails there, or somebody marked one as the latest, run `gh release edit vX.Y.Z --latest` with the newest gateway release.

The checksums are not signed. The macOS app is signed ad hoc, so macOS asks once per saved sign-in after each update ([Keychain and updates](../design/desktop-app.md#keychain-and-updates)). The `PKGBUILD` is an asset of the release; nothing publishes it to the AUR.

## Bumping the agent versions

The image pins the agent CLIs (`CLAUDE_VERSION` and `CODEX_VERSION` in the `Dockerfile`). It does not include Pi or pin its version: install Pi 1.12.0 or newer on the target yourself. `devbox doctor` reports Pi's executable, version, managed extension, configured provider kinds (never credentials) and process detection.

`.github/workflows/bump-agents.yaml` runs every Monday, and by hand from the Actions tab, and compares both with npm's `latest`. When one is behind, it opens a draft PR on `bump/agents-<agent>-<version>` that changes only the Dockerfile pin. The PR body lists the release dates, the hook events the old and new binaries name, and the steps a person still does: re-record the hook fixtures, update `docs/reference/hooks.md`, check the prompt templates. `tests/repo/test_hooks_doc.py` fails on the PR until then. Nothing merges it automatically.

While a `bump/agents-*` PR is open the workflow opens no second one, so close a PR you don't want. A branch left by a closed PR is replaced the next time. Run it by hand with **dry run** checked to see what it would open, in the job summary. The same logic runs locally: `scripts/bump_agents.py --dry-run --body-file /tmp/body.md`.

One-time setup: the workflow needs a `BUMP_PR_TOKEN` secret, because a PR opened with the default `GITHUB_TOKEN` starts no CI and this repository doesn't let Actions open PRs. Create a fine-grained personal access token with **Only select repositories → this repository** and the repository permissions **Contents: Read and write** and **Pull requests: Read and write** (Metadata: Read is added for you). Nothing else. Add it under Settings → Secrets and variables → Actions → **New repository secret**, named `BUMP_PR_TOKEN`. Without it the workflow fails at its first step with that message. Fine-grained tokens expire, so renew it at the date you chose.

## Release gate

Every upgrade restarts the pod and kills the live sessions, so a release has to survive a restart on a staging instance first. devbox-dev runs that gate for every release on its own:

1. devbox-dev's Argo CD Application follows the newest `v*` tag (homelab-deployment `argo-controllers/devbox-dev.yaml`). The release workflow pushes the tag only once its image exists.
2. The Jobs below come from the kustomize component `deploy/kubernetes/components/release-gate`, which devbox-dev adds with `kustomize.components`. They run the image being deployed, as the ServiceAccount `devbox-release-gate`, which homelab-deployment provides with its RBAC and the App's Secret.
3. Before the sync, a PreSync Job runs `python3 -m release_gate snapshot` (`app/devbox/install/release_gate.py`). It starts the canary sessions `gate-claude` (a haiku conversation) and `gate-shell` when they are missing, and `gate-pi` when Pi is installed on the workers pod. Then it records every connected session, and for each Claude or Pi session the conversation it runs (`resume.json`), in the ConfigMap `release-gate-snapshot`.
4. The sync restarts both pods on the new release.
5. A PostSync Job runs `python3 -m release_gate check`. It waits up to 10 minutes for every recorded session to be `connected` again and for each Claude or Pi session to run the same conversation (`claude --resume` or `pi --session`). Each one that doesn't is a failure line in the Job log.
6. It reports the result as a `devbox-dev gate` commit status on the release commit, but only when devbox-dev runs that commit: a PR deployed with `devbox-dev-deploy.sh` runs the gate without reporting it. On a pass, it opens (never merges) a homelab-deployment PR rolling devbox-trial to the release: `argo-controllers/devbox-trial.yaml` and the `apps/devbox-trial-backup/cronjobs.yaml` images, with the release notes. It closes older gate PRs that the new one supersedes. A release devbox-dev never ran (held by `devbox-dev-deploy.sh`, or a failed sync) gets an `error` status that says so, and the next gate's trial PR names it. Both go through the `devbox-release` GitHub App, whose id and key are in OpenBao at `secret/devbox/release-app`.

Merging the trial PR rolls the release out to the deployment that matters. A failed status means the release doesn't go to trial; the Job log names the sessions that didn't come back. Run the gate by hand, from a session with kubectl rights in devbox-dev, with `cd app && RELEASE_GATE_NAMESPACE=devbox-dev python3 -m release_gate snapshot`, a `kubectl rollout restart` of both deployments, and `python3 -m release_gate check --no-report`.

A release made with `scripts/release.sh` gets the same gate once its tag exists. The release PR template (`.github/PULL_REQUEST_TEMPLATE/release.md`) keeps the manual steps for a staging instance without the hooks.

## PR event notifications

The runtime checks the user's recent PRs once a minute (one `gh api graphql` request with two searches, the open PRs and those closed in the last day, using the runtime's own `gh` auth; if `gh` is missing or logged out it skips the pass). The gateway log gets one `github: api reads failing (KIND): REASON` line when its reads start failing or fail in a new way, and `github: api reads work again` when they recover. `devbox doctor` (`github.api`) and **Settings → Integrations → GitHub** (the **PR watcher** row) show the same state; `github.push` and `ci_push` cover the `gh event listen` streams that CI waits on PRs use ([CI waits](../guide/work-items.md#ci-waits-devbox-wait-ci)). A PR belongs to the session whose view URL (`DEVBOX_PUBLIC_URL`/view/NAME) appears in the PR body, else to the session whose cwd has the PR's repository and branch checked out. A PR a session lists with `devbox session set --pr` belongs to that session whoever opened it: the watcher fetches it when the searches did not return it and reports it the same way, except that it never merges it ([work items](../guide/work-items.md)). Events:

| Event | Message |
| --- | --- |
| merged | `github` to the owner, `done` to its parent |
| review (changes requested, comment, approval) | `review` to the owner |
| failed check (new check or new head commit) | `blocker` to the owner |

Seen events persist in `<state>/pr-events.json`. A PR seen for the first time is recorded silently, and a merge only notifies when it happened after the watcher started, so a redeploy or lost state file does not replay old merges. Sessions on remote targets are watched too: the watcher runs in the gateway, the watcher asks the remote helper for each session's repository and branch during its cycle, and messages reach the session through the usual remote delivery. A remote session on an older helper matches by view URL only until the helper updates.

The watcher also keeps a status cache, `<state>/pr-status.json`, mapping each session name to a summary of its PR: `ref`, `url`, `title`, `state` (`OPEN`, `MERGED`, `CLOSED`), `draft`, `review` (GitHub's review decision), `checks` (`SUCCESS`, `PENDING`, `FAILURE`), `failed` (names of failed checks), `mergeable`, `issue` (the closing issue, if any), `updated_at` and `lifecycle`. The lifecycle is one of `draft`, `ready`, `checks_failed`, `changes_requested`, `approved`, `merge_ready`, `merged` or `closed`. It comes from the same once-a-minute query, plus one read for each listed PR the query did not return, so reading the file costs no GitHub calls. A session with several PRs shows its open one, else the newest. A merged PR stays in the file while its session exists; a PR that disappears from the query without merging is dropped.

See also [cheap restarts](../guide/cheap-restarts.md) for resuming a long idle session from a notes hand-off.
