# Validation

The unit suite covers session notes/conflicts, Claude attachment mapping, PID identity/reuse, Codex hook events and daemon state transitions, ambiguous target selection, URL validation, link claim/acknowledgment, authenticated gateway access, cross-origin rejection, startup restoration, and remote helper packaging. Session card coverage includes real Git repositories and linked worktrees, empty ancestor `.git` directories, read-only session listing, and activity timestamps. Node tests cover card sorting/grouping and automatic/explicit terminal display selection; gateway tests cover the registered Driftty backend and Desktop recovery when the bundle is missing.

```sh
python -m pytest app/tests tests -q
node --test app/tests/*.test.cjs
python scripts/check_skills.py
```

`scripts/check_skills.py` lints every `plugins/devbox/skills/*/SKILL.md`: frontmatter present, `name` equal to the directory name, `description` within the Agent Skills limit of 1,024 characters (and `name` of at most 64 lowercase letters, digits and hyphens), and every `devbox` subcommand, `devbox-*` script and MCP tool named in a code span or block must exist in `app/cli.py`, `bin/` or the MCP tool table. Problems print one per line and exit non-zero.

For a real container smoke test:

```sh
docker build -t devbox-test .
sudo bash scripts/install-runtime-profiles.sh
docker run -d --name devbox-ci --cap-drop ALL --security-opt no-new-privileges=true --security-opt seccomp=config/seccomp-docker.json --security-opt apparmor=devbox-workspace --shm-size=1g -p 127.0.0.1:17680:7680 devbox-test
python tests/container_smoke.py
docker rm -f devbox-ci
```

The smoke test uses an isolated session, checks card metadata and both terminal display assets, verifies Driftty selects the registered same-origin backend, executes the notes CLI over a real terminal WebSocket, verifies actual Codex sandbox execution, claims/acknowledges a local link, starts Chrome, fetches noVNC, completes a VNC handshake, opens a remote URL, and cleans up its session. It also checks `devbox doctor` for a working sandbox, the seccomp filter and the bundled tools. The token is read internally and is never printed. CI builds and runs this test on native `linux/amd64` and `linux/arm64` runners, pushes each tested build by digest, and only then publishes the multi-arch tags. The same checks run against Docker and Kubernetes.

To check worker mode, start the same image with `bin/worker-entrypoint` and run `python tests/worker_smoke.py --container <name>`. It checks the readiness probe, that no server, ttyd or Chrome runs, and that a Claude and a Codex pane each end up with one agent record.

For a Kubernetes deployment with an active port-forward:

```sh
python tests/container_smoke.py --namespace devbox --url http://127.0.0.1:17860
```

Remote acceptance checks use a disposable SSH host and a prepared Kubernetes container. Explicitly bootstrap each target, create a session, run `devbox-notes append`, request a local link, and forward a localhost-only preview server. Terminate or replace the target, verify disconnected status, then reconnect explicitly. Narrow selectors must reject multiple ready pods.

Browser acceptance checks cover desktop terminal rendering, coarse-pointer mobile selection, the Chrome panel, and a clickable pending link after popup blocking. Real mobile keyboard/dictation behavior and user account OAuth flows still require the relevant device/account.

Chrome profile persistence is also checked through a forced replacement of a disposable container with a dedicated home volume. Native Codex hook execution is checked with a localhost-only mock provider and no account/model calls.

Replacement, upgrade and rollback use `tests/replacement_check.py`. `seed` creates a session with notes, a Git project with an uncommitted change, a Chrome-profile file and a running command; replace the container or pod, then `verify` checks all of it persisted, that the session waits for an explicit reconnect, and that pressing Enter in the reconnected terminal doesn't rerun the old command. Backup and restore go through `scripts/devbox-backup.sh` (see [operations.md](operations.md)): seed, back up, recreate the volumes empty, restore, verify.

```sh
python tests/replacement_check.py seed --container devbox-ci
docker rm -f devbox-ci && docker run -d --name devbox-ci ... # same volumes, next image
python tests/replacement_check.py verify --container devbox-ci --cleanup
```

Message delivery uses `tests/msg_check.py`, run inside a throwaway devbox, never one whose sessions you use. It creates and deletes sessions, so every phase refuses to run unless `MSG_CHECK_ALLOW=1` is set. It creates sessions `msgchk-a` (three agent panes) and `msgchk-b`/`msgchk-c` (children of one of a's panes) and sends real messages with the real `devbox-msg` and `devbox-status hook`. It checks `SESSION` (refused with several agents) versus `SESSION:PANE`, parent/children/siblings, quiet delivery as context on the next prompt, urgent versus quiet nudging, the Stop hook blocking once without a loop, and delivery after a restart. The agents are fake (a process named `claude` that calls the real hooks), so it needs no Claude login and doesn't show how a real Claude or Codex acts on the hook output.

```sh
kubectl -n devbox exec -i deploy/devbox -- env MSG_CHECK_ALLOW=1 python3 - live < tests/msg_check.py     # about 1 minute
kubectl -n devbox exec -i deploy/devbox -- env MSG_CHECK_ALLOW=1 python3 - seed < tests/msg_check.py
kubectl -n devbox rollout restart deploy/devbox
kubectl -n devbox exec -i deploy/devbox -- env MSG_CHECK_ALLOW=1 python3 - verify --cleanup < tests/msg_check.py
```
