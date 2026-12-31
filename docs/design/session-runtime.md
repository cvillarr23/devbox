# Design: a separate session runtime

Status: proposed.

This document proposes splitting devbox into two pods on Kubernetes:

- a **gateway** that serves the web UI, the API and the browser;
- a long-lived **workers** pod that runs the sessions.

Restarting the gateway then no longer ends the agents, shells and jobs that run in the sessions.

## Problem

Today one pod runs everything: the HTTP server, ttyd, Chrome, and every session's zellij server with its agents and shells. Any change that replaces the pod ends all of those processes. That includes a release, a configuration change and a patch to the Deployment.

On startup devbox restores what it can:

- It recreates each session that was connected.
- It resumes the agent's last conversation from `sessions/<name>/resume.json` (see [Operations](../operations/README.md#what-persists)).

Some things are still lost:

- Running commands, background jobs, dev servers and port forwards end.
- An agent that was mid-turn stops, and continues only when someone resumes it.
- The first turn after a restart re-reads the whole conversation with no prompt cache.

Sessions on remote targets (`ssh` and `kubernetes` environments) already survive a devbox restart. Their zellij runs on the target. Only the relay between devbox and the target drops, and on startup devbox reattaches to the still-running remote zellij instead of recreating it (if the target restarted, the helper recreates it detached with the resume layout). This design uses that same path for the default sessions.

## Goals and non-goals

Goals:

- A gateway restart (release, configuration change, crash) keeps every session's processes running. Sessions reattach automatically when the gateway comes back.
- The workers pod restarts only for its own, rarer updates. When it does, sessions come back the way they do today: restored, with the conversation resumed.
- Agents keep every capability they have today: `devbox msg`, notes, `devbox spawn`, `devbox wait`, `devbox open`, port forwards, status hooks, and cluster and secret access.
- Migration and rollback lose no session data.

Non-goals:

- More than one workers pod, or scheduling sessions across nodes.
- Keeping Chrome running across gateway restarts.
- Docker Compose deployments. They keep the single-container layout.

## Architecture

```text
            browser
               │ HTTPS
┌──────────────▼───────────────────────┐        ┌───────────────────────────────────────┐
│ gateway pod (devbox)                 │        │ workers pod (devbox-workers)          │
│                                      │        │                                       │
│  server.py  ── API, dashboard, auth  │ kubectl│  remote helper (rpc, attach, forward) │
│  ttyd ×N    ── one per session ──────┼─exec──►│  zellij server per session            │
│  Remote ×N  ── JSON-lines control ───┼───────►│    agents, shells, jobs               │
│  Chrome, Xvfb, x11vnc, noVNC         │        │  hooks / Pi extension → helper state  │
│                                      │        │  gh, bao, kubectl, claude, codex      │
│  PVC devbox-gateway: state, Chrome   │        │  PVC devbox: home, helper state       │
│  SA: exec into workers pod only      │        │  PVC devbox-workspace: projects       │
└──────────────────────────────────────┘        │  kubeconfig, SSH, OpenBao SA          │
                                                └───────────────────────────────────────┘
```

The workers pod is an ordinary `kubernetes` environment in the gateway's `environments.yaml`:

```yaml
environments:
  workers:
    type: kubernetes
    namespace: devbox
    selector: app=devbox-workers
    container: workers
```

Every connection the gateway has to a workers session is a `kubectl exec` into that pod:

- the session's terminal (`remote.py attach`, which joins or starts the session's zellij);
- its control channel (`remote.py rpc`);
- each port forward (`remote.py forward`).

Each terminal websocket is one zellij client, and zellij sizes the session to its smallest client. So only viewers in use stay attached. The gateway pings each terminal websocket and cuts off a browser that stops answering. A dashboard page that is hidden lets its terminals go, and a terminal that is shown but idle changes to `zellij watch`, which does not count towards the size (see the PM workspace design, section 3).

When the gateway restarts, these connections drop. Zellij and everything under it keep running. The restored gateway reattaches each session that was connected, with bounded retries if the workers pod is unreachable.

The reverse also holds. When the workers pod restarts (an upgrade, an out-of-memory kill, an eviction or a node drain), the gateway's once-a-second poll sees the control connection fail, marks the session disconnected and starts the same bounded-retry restore it runs at startup. Each attempt looks up the new pod, waits for it, reinstalls the helper if needed (`auto_bootstrap`) and recreates the session with its agent resumed. A session that the user ends, or reconnects successfully by hand, stops its automatic retries; a failed reconnect leaves them running. Local sessions are not affected.

The workers pod runs no HTTP server. It has no state that the gateway needs to read directly.

## 1. The workers image

**Decision:** the workers pod uses the devbox image with a separate entrypoint, `bin/worker-entrypoint`.

The entrypoint:

1. Prepares the home directory, as the gateway entrypoint does (`devbox-setup-home`).
2. Installs the remote helper from the image's own `/opt/devbox/app` into `~/.local/share/devbox`, as the gateway's bootstrap would. A fresh workers pod is then usable before any gateway has connected to it.
3. Runs `sleep infinity` under tini. There is no server, ttyd or Chrome. Readiness is an exec probe that checks `zellij` and `python3` are on `PATH`, which is the helper's `hello` check.

Why the same image and not a slimmer one:

- The workers pod needs every tool that sessions use today: `gh`, `bao`, `kubectl`, `claude`, `codex`, `zellij`, `jq`, Go, git and the shell setup. That is nearly the whole image. Leaving out Chrome, Xvfb, noVNC and ttyd would save a few hundred megabytes on a node that already caches the image for the gateway.
- One image means one build, one version pin and one vulnerability stream. A second image would need its own Dockerfile, CI job, release pin and manifest check.
- The pod's security settings (UID 1000, all capabilities dropped, the AppArmor and seccomp profiles) apply unchanged.

**Hooks inside the workers pod.** The image installs managed agent hooks (`/etc/claude-code/managed-settings.json`, `/etc/codex/requirements.toml`) that point at `/opt/devbox/app/devbox-status`. The remote helper also installs user-level hooks that point at `~/.local/share/devbox/devbox-status`. In the workers pod, both would fire for every event. Pi uses the managed extension from the bundle, loaded with `--extension` by the helper's launch or resume command and by its `pi` shim for a manual Pi in a session; nothing is written into `~/.pi`. The worker entrypoint has to make sure each event is recorded once. Pick one of these when implementing:

- Point the managed hooks at the helper copy, so the managed and user hooks are the same command and the user copy is skipped.
- Or give both copies the same state directory, so a duplicate write is a harmless overwrite of the same record.

Either way, a test has to show that Claude, Codex and Pi sessions in the workers pod produce one agent record per pane.

**Which code runs where.** The tools come from the workers image. The devbox app logic on the workers side comes from the helper bundle, which the gateway pushes on bootstrap:

- spawn layouts;
- resume commands;
- message delivery;
- the `devbox` CLI shims.

A gateway release can therefore change the session logic without restarting the workers pod (see [Upgrades](#5-upgrades)).

## 2. Storage

Both volumes on the reference cluster are `ReadWriteOnce` and node-local (rawfile). Only one pod can mount each one.

**Decision:** the workers pod owns the data that agents and shells use, and the gateway gets a small volume of its own.

| Volume | Owner | Mount | Contents |
|---|---|---|---|
| `devbox` (existing) | workers | `/data` | `home/`: agent logins and conversation history (`~/.claude`, `~/.codex`, and `~/.pi` when Pi is installed), Git and SSH config, dotfiles, the helper (`~/.local/share/devbox`). `state/`: the helper's state, with `DEVBOX_STATE_DIR=/data/state` set on the workers pod |
| `devbox-workspace` (existing) | workers | `/workspace` | projects and worktrees |
| `devbox-gateway` (new, about 5Gi) | gateway | `/data` | `state/`: `runtime.json`, notes, session metadata (parent links), the outbox for offline targets, `access-token`, `pr-events.json`. `home/`: the Chrome profile and the gateway's own `gh` login |

Why this split:

- Resume depends on the agents' conversation history, which lives in their home directory. It has to be in the pod where the agents run.
- The workers pod keeps the existing large volumes, so migration copies only the gateway's state, which is a few megabytes.
- The gateway's state is what the UI and the control plane read: the session list, notes, the message routing outbox and the access token. None of it has to be shared with the workers pod.

Alternatives rejected:

- **One shared ReadWriteMany volume.** The node-local storage class has no RWX mode. An NFS or Longhorn class adds a network filesystem under every `git` and build operation, and two pods writing the same JSON state files would need locking that devbox does not have.
- **Both pods on one node sharing a hostPath.** This ties the two lifecycles together again (a node drain takes both), and the pods stay confined with no hostPath mounts.
- **The gateway owns home and the workers mount it read-only.** Agents write to their home all the time: logins, conversation history, caches.

The helper inside the workers pod keeps its own state directory. The agent status records, `resume.json` and the message inboxes live there. The gateway reads them through the `snapshot` call each second.

### Backup

`scripts/devbox-backup.sh` today stops one Deployment and archives every PVC it mounts. With two Deployments:

- **Gateway backup** (`--deployment devbox`): stops the gateway for about a minute. Sessions keep running and reattach afterwards. It is cheap enough to run on any schedule.
- **Workers backup** (`--deployment devbox-workers`): stopping the workers pod ends the sessions, so a consistent backup of home and the workspace is part of a planned workers restart. Between those, an optional `--live` mode archives the workspace and home without stopping the pod. That copy is crash-consistent: Git repositories survive it, but a file being written can be torn. The script labels such archives as live.

Restore stays per Deployment, and each archive set records the Deployment it came from.

### Staging instance

A staging instance uses the same two-Deployment layout, so release candidates are tested the way they run in production. Its volumes are separate, and it has its own workers pod.

## 3. Credentials and secrets

**Decision:** every credential that agents use moves to the workers pod. The gateway keeps one narrow credential that lets it reach the workers pod.

Moves to the workers pod:

- The cluster kubeconfig, mounted as a directory outside the PVC with `KUBECONFIG` pointing at it. This is the same pattern as today, so rotation reaches the pod without a restart.
- SSH keys and `~/.ssh/config` for `ssh` environments. Sessions started in the workers pod run their own `ssh`, and the gateway's `ssh` environments, if any, keep their own copy.
- The OpenBao Kubernetes-auth ServiceAccount (`automountServiceAccountToken: true` on the workers pod, the baseline role and policy) and the elevation-broker client. Elevation requests carry the session name. The session names do not change in the split, so the broker's per-session tokens keep working.
- `gh` logins for agents.

Stays with the gateway:

- The devbox access token and the web UI's authentication.
- Its own `gh` login for the PR event watcher.
- A ServiceAccount whose token can only reach the workers pod. It is bound to a Role in the workers' namespace:

  ```yaml
  rules:
    - apiGroups: [""]
      resources: [pods]
      verbs: [get, list]
    - apiGroups: [""]
      resources: [pods/exec]
      verbs: [create]
  ```

  It does not get `secrets`, `serviceaccounts/token` or any cluster-wide rights.

The `kubernetes` environment type today needs a kubeconfig `context`. To use the gateway's in-cluster ServiceAccount, `context` becomes optional. Without it, `kubectl` uses the pod's in-cluster configuration, which it does by default when no kubeconfig is set.

Blast radius after the split:

- An agent in the workers pod has the credentials it has today, and no longer shares a pod with the gateway's access token or exec credential.
- Narrowing the agents' cluster rights applies to the workers pod's kubeconfig, and that work is independent of this design.
- The gateway's credential can exec into the workers pod, which is equivalent to running as the agents. That is the same trust the gateway holds today, when it runs the agents itself.

## 4. Identity, messaging, hooks and spawn across the split

Everything an agent can do in a session already has a remote path, because the same code serves `ssh` and `kubernetes` targets. In the workers pod, session processes run with the helper's shims first on `PATH`. The shims set `DEVBOX_REMOTE=1`, so the `devbox`, `devbox-msg`, `devbox-notes` and `devbox-open` commands, and the MCP server, queue requests through the helper instead of the gateway's local socket. The image's own copies (`/opt/devbox/bin/devbox` and `/opt/devbox/app/mcp_server.py`), which agents sometimes call by absolute path, do the same when the gateway's control socket is absent and the helper is installed. When neither the socket nor the helper exists, they fail with an error that names both.

| Capability | How it crosses the split | Where the data lives |
|---|---|---|
| Session identity | Zellij session name equals devbox session name on both sides; `DEVBOX_SESSION` is set by `attach` | gateway `runtime.json` |
| Status hooks | Hooks write agent records in the workers pod; the gateway reads them through `snapshot` every second | workers helper state |
| Session folder | The gateway makes `sessions/<name>/` when a session starts or comes back, and its first `meta` write makes the one on the workers pod. Hooks never make it, so a hook that runs as a killed agent exits cannot bring it back. A kill archives both copies, each to `sessions/.archive/<name>-<ns>` on its own side (see [Ended sessions on the target](#ended-sessions-on-the-target)) | gateway state; workers helper state |
| `devbox msg send` | Request queued in the helper, answered by the gateway's router on the next `snapshot` | — |
| Message delivery | Gateway calls `deliver`; while the workers pod is unreachable, messages wait in the gateway outbox and flush oldest-first on reconnect | workers inboxes; gateway outbox |
| Uploads | The dashboard sends a file in chunks; the gateway relays each to the helper's `upload` operation, which writes it in the session's working directory | the session's checkout |
| Urgent-message nudges | The helper nudges idle agents inside each `snapshot` | workers |
| Session metadata | The gateway owns `meta.json` and mirrors it to the helper's `meta` operation on connect, on spawn and after each change | gateway state, copy in workers state |
| Notes | Request relayed to the gateway | gateway state |
| `devbox spawn`, `kill`, `wait` | Request relayed; the gateway runs the lifecycle and calls `spawn`, or `kill` and then `archive`, on the helper | gateway `runtime.json` (parent links in session metadata) |
| `--worktree` on spawn | Gateway calls the helper's `worktree`; the worktree is created in the workers pod's `/workspace` | workers |
| Resume after a zellij restart | `attach` recreates a dead zellij from the resume layout | workers `resume.json` |
| `devbox open`, OAuth callbacks | Request relayed; the gateway opens the URL in its Chrome or the viewer's browser, forwarding a workers `localhost` port when needed | — |
| Port forwards and previews | One `kubectl exec … remote.py forward PORT` per TCP connection | — |

Gaps to close:

- **Default environment.** Dashboard-created sessions and top-level spawns default to `local`. A new setting, `DEVBOX_DEFAULT_ENVIRONMENT=workers`, makes the workers pod the default. Children already inherit their parent's environment. `local` stays available for maintenance shells in the gateway.
- **PR event notifications.** The watcher matches a PR to a session by the session's view URL in the PR body, or by a local checkout. Remote sessions are skipped today. The view-URL match works for any session. The checkout match needs the workers session's repository and branch, which the helper can report in `snapshot`.
- **Relay latency.** A relayed request waits for the next one-second poll, and it fails after 30 seconds if the gateway is offline. A request made during a gateway restart therefore fails with "Devbox control connection is offline". That is acceptable for interactive use. The gateway runs each relayed request as a task of its own, limited to 90 seconds, so a slow or hung request delays only its own answer. Other sessions' requests, nudges, notifications and the PR watcher keep running. `devbox wait` already re-asks in slices. Message sends could queue in the helper and retry, which is a follow-up if it proves noisy.
- **One control connection per session.** Each session has its own `kubectl exec` control process. With a few dozen sessions that is fine. A shared connection per environment would cut the exec count, but it is not needed for this design.

### Ended sessions on the target

Ending a session archives the gateway's `sessions/<name>/` and then, in the background, the target's. The two archives hold different files: the target's has the agent records, `resume.json` and the message inbox.

- **After the local cleanup.** The gateway first deletes the Zellij session (bounded, best effort) and finishes its own cleanup. Only then does it call the helper's `archive` operation, so a target that fails or hangs there never holds up a kill.
- **Unread messages first.** When the session handed over (`devbox succeed`), the gateway first calls the helper's `take-unread` operation and forwards the unread messages to the successor. This is best effort and tried once, for at most 20 pages and about 30 seconds: if it fails, the gateway restarts first or the helper is too old, messages stay in the folder and are not forwarded. A page whose reply or delivery fails is already marked read there; the gateway logs it. They can arrive after the messages the gateway had queued.
- **By uid, not name.** The helper moves a folder only while its `meta.json` still has the ended session's uid. Another gateway may use the same target, and a later session may use the same name.
- **Only once Zellij is gone.** The helper leaves a folder while its Zellij session still runs, or when Zellij cannot say, because the agent may still use it. The folder stays pending.
- **Retried.** The gateway notes the folder in `target-archive.json` in its state directory before it asks. Whatever could not be archived (an unreachable target, an older helper) is sent again in the background when a session connects to that target, at most once every 5 minutes per target, however many sessions reconnect. The list keeps the newest 500 folders.
- **A reused name.** A new session that takes the name of a pending folder has it archived first, over a separate connection and for about 5 seconds at most. If that fails, the session starts anyway and takes the folder over: it inherits the old session's message inbox, agent records, pending prompts and `resume.json`, and the folder is archived when the new session ends.
- **Not removed.** Archives stay on the target, as they do on the gateway. Delete old folders under the target's `sessions/.archive/` when you need the space.

Folders left by sessions that ended before devbox did this stay where they are. A target cannot tell them from the folders of another gateway's disconnected sessions, so devbox has no command to clean them up. Move one by hand only when no gateway that uses the target still lists its session.

### Chrome and VNC

**Decision:** the browser stays in the gateway.

- It is part of the UI. The viewer reaches it through the gateway's noVNC, and its profile lives on the gateway volume.
- Agents reach it the way remote sessions do today: `devbox open` is relayed, and a page served on a workers `localhost` port is forwarded into the gateway's loopback.
- Chrome restarts with the gateway. Open tabs are lost, but the profile with its logins and cookies persists. This is accepted: browser state is cheap to recreate, and moving Chrome to the workers pod would put a display server and a VNC endpoint next to the agents with no benefit to session survival.

### Attention

**Decision:** attention is judged on the gateway.

- The status hub computes each session's [attention](attention.md) level, reason and workflow steps from the tree node, which already merges the remote snapshot, the PR cache, CI waits and the widget counters.
- The user's dismissals, snoozes and seen marks are in `sessions/<name>/attention.json` on the gateway volume. That file is never mirrored to the workers pod.
- A workers-pod session is judged exactly like a gateway one, and no helper change or capability is involved.

## 5. Upgrades

The two Deployments have independent image pins. Both point at a devbox release. The gateway moves with every release, and the workers pod only when it has to.

### Gateway upgrade (frequent)

1. The gateway pod is replaced (`Recreate`). Terminals and control connections drop. Processes in the workers pod keep running.
2. On startup, the gateway reattaches every workers session that was connected, retrying with backoff (15 s, 30 s, 60 s, 120 s and 375 s, about 10 minutes in total) if the workers pod is unreachable. It does not create or delete any zellij session in the workers pod.
3. The gateway compares the helper's version with its own. On a mismatch, it reinstalls the helper bundle before it reattaches. Running processes are not affected: the agents' hooks and CLI calls pick up the new files on their next call.

This needs two changes:

- The helper's `hello` reports the release version and a protocol number. Today it returns a fixed `{'version': 1}`.
- The gateway re-bootstraps automatically when the version differs. A gateway supports helpers of the current protocol and the one before it, so a rollback of the gateway alone keeps working.

### Workers upgrade (rare)

The workers image changes only for tool updates, such as a new `claude`, `codex`, `zellij`, `gh` or base image. The agent CLIs are pinned in the image and do not update themselves, so their releases decide how often this happens. Batch them.

A workers upgrade is announced the same way a whole-devbox restart is announced today. It replaces the workers pod, and every session comes back through the existing restore path: zellij recreated, the conversation resumed, nothing auto-run. The gateway stays up throughout. It shows the sessions as disconnected and retrying, then reattaches.

A changed zellij version in the workers image may not see a server started by the previous version: 0.46.2 can't see a 0.41.2 session, but it can use a 0.44.0 one. That is fine, because a workers upgrade restarts every zellij server anyway. The gateway and workers images may have different zellij versions, because every zellij command for a session runs on the workers pod.

### GitOps

Each Deployment's image is set in the overlay. The release tag pins the manifests and the gateway image together, as today. The workers image tag is a separate overlay value that is bumped only when needed. The manifest check enforces that it names a published release.

## 6. Migration, rollback and test plan

### Migration from a single pod

The migration is one planned restart. Sessions come back resumed, as after any restart today, and from then on they live in the workers pod.

1. Back up the existing Deployment.
2. Create the `devbox-gateway` PVC. With devbox stopped, copy `/data/state` from the `devbox` PVC to the new volume, and the Chrome profile (`/data/home/.config/devbox-chrome`) with it.
3. Apply the new manifests in one sync:
   - The workers Deployment takes over the `devbox` and `devbox-workspace` PVCs and the agent credentials.
   - The gateway Deployment gets `devbox-gateway`, the exec Role and `DEVBOX_DEFAULT_ENVIRONMENT=workers`.
   - The gateway's `environments.yaml` gains `workers`.
4. On first start, the gateway runs a one-time session migration (`devbox migrate-sessions --to workers`, which is idempotent). It rewrites each `local` entry in `runtime.json` to the `workers` environment, keeps its port and working directory, and marks it for restore.
5. The restore path reattaches each session. The workers pod has no zellij running yet, so `attach` creates each session from its resume layout. The workers pod's home is the old home and its helper state is the old state directory, so `resume.json` and the agent records are already where `attach` expects them.

The old state directory stays on the `devbox` PVC. The workers pod sets `DEVBOX_STATE_DIR=/data/state`, so its helper uses that directory, so the agent records, `resume.json` and the inboxes carry over. The gateway's copy holds the session list, the notes and the routing state. After migration, each side ignores the other's files.

### Rollback

- **Gateway only:** revert the gateway's image pin. Sessions keep running, and the older gateway reattaches. The helper protocol rule (current and previous) covers the skew.
- **Back to a single pod:**
  1. Back up.
  2. Run `devbox migrate-sessions --to local` on the gateway.
  3. Revert the manifests, so that the single pod mounts `devbox` and `devbox-workspace` again.
  4. Copy the gateway's state back into `/data/state`.

  Sessions come back through local restore and resume. The workers pod's processes end, as on any single-pod restart today. No session data is lost, because the projects, home and conversation history never left the `devbox` volumes.

### Test plan on a staging instance

Run all of these on a staging instance with its own volumes, never on the production instance:

1. **Gateway restart keeps processes.** Start two workers sessions: a Claude agent mid-turn, and a shell running a long job (`sleep 3600; date > done` or a dev server). Run `kubectl rollout restart deploy/devbox`. Afterwards both sessions are connected with no click, the job is still running (same PID), and the agent's turn completed with no resume.
2. **Workers restart degrades to resume.** Restart `deploy/devbox-workers`. The gateway stays up. Sessions show retrying, then come back with the conversation resumed in the main pane, and no command or initial prompt is auto-run.
3. **Unreachable workers.** Scale the workers to 0, restart the gateway, and check that sessions show the retry status and give up after the last retry. Scale the workers back to 1 and press Reconnect.
4. **Cross-split operations.** From a workers session:
   - `devbox msg send` to the parent and to a sibling;
   - receive a message while the workers pod is down (outbox flush);
   - `devbox-notes append`;
   - `devbox spawn --worktree`, then `devbox wait` and `devbox kill --children`;
   - `devbox open` of a workers `localhost` URL in the gateway Chrome;
   - a Claude OAuth login callback;
   - a port forward preview.
5. **Hooks.** One agent record per pane for Claude, Codex and Pi in the workers pod, and states change from working to idle to done on the dashboard.
6. **Credentials.** In a workers session, `kubectl auth can-i` matches the workers kubeconfig, and the OpenBao baseline login and an elevation request work. In the gateway, the ServiceAccount can exec into the workers pod and nothing else (`kubectl auth can-i --list`).
7. **Helper version skew.** Deploy a newer gateway against an older workers pod. The helper is reinstalled automatically, and the step 4 checks still pass. Roll the gateway back, and the checks still pass.
8. **Migration and rollback.** On a staging instance that runs as a single pod with live sessions: migrate, check step 1, roll back to a single pod, and confirm that the sessions are restored with their conversations.
9. **Backup.** Run a gateway backup with sessions running, and check that they reattach afterwards. Run a workers backup in live mode, and restore it into a scratch PVC.

## Risks and open questions

- **Long-lived exec connections.** Every terminal, control channel and forward is a `kubectl exec` stream through the API server. An API server restart or a kubelet stream timeout drops them all at once. The poller already marks a dropped control connection disconnected. Whether it should reattach automatically, as startup restore does, rather than wait for a page open or Reconnect, is worth measuring on the staging instance.
- **Resource sizing.** Agents, builds and Chrome share one pod's limits today. After the split, the workers pod takes most of the CPU and memory, and the gateway needs about 1 CPU and 1Gi for Chrome.
- **Node pinning.** Both workers volumes are node-local, so the workers pod can only run on that node, as today. The gateway's new volume is also node-local, but it can live on any node.
- **Workers pod restarts for reasons outside devbox** (node reboot, eviction) behave like a workers upgrade.

## Implementation plan

devbox:

1. A workers entrypoint and image mode: `bin/worker-entrypoint`, the helper installed from the image, a readiness probe, and single recording of hook events.
2. A `kubernetes` environment without `context` (in-cluster ServiceAccount), and the gateway's exec Role in `deploy/kubernetes`.
3. The helper reports its release and protocol version. The gateway re-bootstraps on a mismatch and accepts the previous protocol.
4. A `DEVBOX_DEFAULT_ENVIRONMENT` setting for dashboard sessions and top-level spawns.
5. A `devbox migrate-sessions --to workers|local` command, which rewrites `runtime.json` and is idempotent.
6. PR event notifications for remote sessions: the helper reports the repository and branch in `snapshot`.
7. `devbox-backup.sh` per Deployment, with a `--live` mode for the workers volumes.
8. Workers manifests in `deploy/kubernetes` (or an overlay), and operations docs for the two-pod layout, upgrades and backups.

Deployment repository:

1. Wire the two-pod layout and the new gateway PVC on the staging instance, then run the test plan.
2. Move the kubeconfig, SSH, OpenBao ServiceAccount and elevation-broker client mounts to the workers pod, and give the gateway its exec-only Role.
3. Migrate the production instance in one announced restart, after the staging test plan has passed.
4. Back-up schedule: gateway on a schedule, workers with each workers upgrade, plus live workspace archives.
