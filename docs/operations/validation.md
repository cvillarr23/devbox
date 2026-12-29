# Validation

The unit suite covers session notes/conflicts, Claude attachment mapping, PID identity/reuse, Codex hook events and daemon state transitions, ambiguous target selection, URL validation, link claim/acknowledgment, authenticated gateway access, cross-origin rejection, startup restoration, and remote helper packaging. Session card coverage includes real Git repositories and linked worktrees, empty ancestor `.git` directories, read-only session listing, and activity timestamps. Node tests cover card sorting/grouping and automatic/explicit terminal display selection; gateway tests cover the registered Driftty backend and Desktop recovery when the bundle is missing.

```sh
python -m pytest tests -q
node --test 'tests/web/**/*.test.{cjs,mjs}'
python scripts/check_skills.py
```

`scripts/check_skills.py` lints every `plugins/devbox/skills/*/SKILL.md`: frontmatter present, `name` equal to the directory name, `description` within the Agent Skills limit of 1,024 characters (and `name` of at most 64 lowercase letters, digits and hyphens), and every `devbox` subcommand, `devbox-*` script and MCP tool named in a code span or block must exist in `app/devbox/cli/cli.py`, `bin/` or the MCP tool table. Problems print one per line and exit non-zero.

For a real container smoke test:

```sh
docker build -t devbox-test .
sudo bash scripts/install-runtime-profiles.sh
docker run -d --name devbox-ci --cap-drop ALL --security-opt no-new-privileges=true --security-opt seccomp=config/seccomp-docker.json --security-opt apparmor=devbox-workspace --shm-size=1g -p 127.0.0.1:17680:7680 devbox-test
python tests/smoke/container_smoke.py
docker rm -f devbox-ci
```

The smoke test uses an isolated session, checks card metadata and both terminal display assets, verifies Driftty selects the registered same-origin backend, executes the notes CLI over a real terminal WebSocket, verifies actual Codex sandbox execution, claims/acknowledges a local link, starts Chrome, fetches noVNC, completes a VNC handshake, opens a remote URL, and cleans up its session. It also checks `devbox doctor` for a working sandbox, the seccomp filter and the bundled tools. The token is read internally and is never printed. CI builds and runs this test on native `linux/amd64` and `linux/arm64` runners, pushes each tested build by digest, and only then publishes the multi-arch tags. The same checks run against Docker and Kubernetes.

The `kind` workflow runs the same test against `deploy/kubernetes` in a [kind](https://kind.sigs.k8s.io/) cluster on amd64 and arm64 runners, under `config/seccomp-kubernetes.json`. It runs on pull requests that change the seccomp profiles, `deploy/kubernetes` or the kind smoke files, and by hand from the Actions tab. It is not part of a release. The pod runs without AppArmor there, so the AppArmor profile is not covered, and the node's open-file limit is capped at 1,048,576.

To check worker mode, start the same image with `bin/worker-entrypoint` and run `python tests/smoke/worker_smoke.py --container <name>`. It checks the readiness probe, that no server, ttyd or Chrome runs, and that a Claude and a Codex pane each end up with one agent record.

`tests/smoke/bytecode_check.py` fails when the image would compile devbox's code on an attach. CI runs it in the image: `docker exec -i devbox-ci python3 - < tests/smoke/bytecode_check.py`.

`tests/smoke/pane_check.py` drives the installed Zellij as devbox does, with a fake agent: it spawns a session, reads the screen, answers a folder-trust prompt, sends a line to a pane without focus and past two viewers on different panes, then kills the session and restores it with its conversation. On Zellij 0.44 or later it also opens a narrow read-only viewer (`zellij watch`) and checks that the session keeps its size and that the viewer ends on a hangup. Run it for each Zellij version that a target may have. It keeps its home, state and Zellij sockets in a temporary directory, so it is safe beside live sessions. CI runs it in the image and against Homebrew's Zellij:

```sh
python tests/smoke/pane_check.py                                                  # this checkout, the zellij on PATH
docker exec -i devbox-ci python3 - --scroll-region < tests/smoke/pane_check.py    # inside the image
```

`--scroll-region` also sends a scroll region whose top is below its bottom, and checks that the session survives. Zellij 0.41.2 crashes on it and the whole session ends, so pass it only for the image's own Zellij.

For a Kubernetes deployment with an active port-forward:

```sh
python tests/smoke/container_smoke.py --namespace devbox --url http://127.0.0.1:17860
```

Remote acceptance checks use a disposable SSH host and a prepared Kubernetes container. Explicitly bootstrap each target, create a session, run `devbox-notes append`, request a local link, and forward a localhost-only preview server. Terminate or replace the target, verify disconnected status, then reconnect explicitly. Narrow selectors must reject multiple ready pods.

Browser acceptance checks cover desktop terminal rendering, coarse-pointer mobile selection, the Chrome panel, and a clickable pending link after popup blocking. Real mobile keyboard/dictation behavior and user account OAuth flows still require the relevant device/account.

Chrome profile persistence is also checked through a forced replacement of a disposable container with a dedicated home volume. Native Codex hook execution is checked with a localhost-only mock provider and no account/model calls.

Replacement, upgrade and rollback use `tests/smoke/replacement_check.py`. `seed` creates a session with notes, a Git project with an uncommitted change, a Chrome-profile file and a running command; replace the container or pod, then `verify` checks all of it persisted, that the session waits for an explicit reconnect, and that pressing Enter in the reconnected terminal doesn't rerun the old command. Backup and restore go through `scripts/devbox-backup.sh` (see [operations](README.md)): seed, back up, recreate the volumes empty, restore, verify.

```sh
python tests/smoke/replacement_check.py seed --container devbox-ci
docker rm -f devbox-ci && docker run -d --name devbox-ci ... # same volumes, next image
python tests/smoke/replacement_check.py verify --container devbox-ci --cleanup
```

Message delivery uses `tests/smoke/msg_check.py`, run inside a throwaway devbox, never one whose sessions you use. It creates and deletes sessions, so every phase refuses to run unless `MSG_CHECK_ALLOW=1` is set. It creates sessions `msgchk-a` (three agent panes) and `msgchk-b`/`msgchk-c` (children of one of a's panes) and sends real messages with the real `devbox-msg` and `devbox-status hook`. It checks `SESSION` (refused with several agents) versus `SESSION:PANE`, parent/children/siblings, quiet delivery as context on the next prompt, urgent versus quiet nudging, the Stop hook blocking once without a loop, and delivery after a restart. The agents are fake (a process named `claude` that calls the real hooks), so it needs no Claude login and doesn't show how a real Claude or Codex acts on the hook output.

```sh
kubectl -n devbox exec -i deploy/devbox -- env MSG_CHECK_ALLOW=1 python3 - live < tests/smoke/msg_check.py     # about 1 minute
kubectl -n devbox exec -i deploy/devbox -- env MSG_CHECK_ALLOW=1 python3 - seed < tests/smoke/msg_check.py
kubectl -n devbox rollout restart deploy/devbox
kubectl -n devbox exec -i deploy/devbox -- env MSG_CHECK_ALLOW=1 python3 - verify --cleanup < tests/smoke/msg_check.py
```

## Fresh work Mac

This checklist replaces the one in #46. It runs on a work Apple Silicon Mac with a fresh Docker Desktop install, following only the README's [Work Mac](../../README.md#work-mac-released-image-no-build) steps and [work-machine.md](../install/work-machine.md). Use no personal credentials and no dotfiles. CI covers the same compose on `linux/arm64` with a fake proxy and CA (`tests/smoke/work_check.py`). What it can't cover is Docker Desktop itself (no AppArmor, file-sharing ownership), real logins and the corporate network. Post the results, `devbox report` output (secrets, emails and home paths are redacted) and Docker Desktop version on #46.

- [ ] **Install:** the README commands download the three files at the release tag. `docker compose pull` fetches the arm64 image, with no build, and `docker compose up -d` turns healthy (`docker compose ps`).
- [ ] **Doctor:** `docker compose exec devbox devbox doctor` shows the following, and every tool is `ok`:
  - `platform.machine: aarch64`
  - `confinement.apparmor: null` (no AppArmor in Docker Desktop's kernel)
  - `confinement.seccomp: 2`
  - `sandbox.supported: true`
- [ ] **Dashboard:** it opens at <http://localhost:7680> with the access token, and a new session's terminal starts Zsh in `/workspace`.
- [ ] **Claude:** `claude` logs in with the work account through the paste-code flow and runs a prompt in a work repo.
- [ ] **Codex:** `codex login --device-auth` logs in (or, if device codes are off, the `localhost:1455` callback is pasted with `curl`). `codex` runs a prompt and a sandboxed command.
- [ ] **gh:** `gh auth login --web` logs in through the device flow. After `gh auth setup-git`, a branch is pushed and a draft PR is opened on a work repo, then closed.
- [ ] **Projects mount:** from a devbox terminal, `touch /workspace/devbox-check` succeeds. Editing a file you own on the Mac works, and new files show as owned by you on the Mac.
- [ ] **Persistence:** after `docker compose down && docker compose up -d`, the sessions are restored and claude, codex and gh are still logged in, with no new login. `docker volume ls` lists `devbox-work_claude`, `devbox-work_codex`, `devbox-work_gh`, `devbox-work_home` and `devbox-work_state`, and no `devbox_*` volume was touched.
- [ ] **Proxy and CA** (if the network has them): with `HTTPS_PROXY`, `NO_PROXY` and `DEVBOX_CA_CERTS` set as in work-machine.md, these succeed in a session terminal with no certificate errors:
  - `curl -I https://registry.npmjs.org`
  - `npm view left-pad version`
  - `/opt/venv/bin/pip download --no-deps -d /tmp requests`
  - `git ls-remote https://github.com/cvillarr23/devbox`
  - `claude` and `codex` prompts
- [ ] **Components:** `devbox-setup-home --dotfiles <checkout> --dotfiles-arg=--components=none` finishes and changes nothing. Without it, no dotfiles or Roo Coder are installed.
- [ ] **Browser:** the **Browser** panel opens Chrome, and `devbox-open --target remote https://example.com` loads.
- [ ] **Upgrade:** re-downloading the files at a newer tag, then `docker compose pull && docker compose up -d`, keeps every login.

## Native Mac target

`tests/smoke/mac_target_smoke.py` drives a session host over SSH the way the gateway does. It runs bootstrap and then the `hello` and `doctor` RPCs. It spawns a session whose agent is a fake `claude` (`exec -a claude sleep`) and waits for the snapshot to find it in pane 0 at the right cwd. It then kills the session, restores it without a client, and round-trips a port forward to an echo server on the target. Its fake agent, repo and echo server live in a temp directory on the target, which it removes afterwards. CI runs it on an Apple Silicon `macos-latest` runner against the runner's own sshd, with `path` pointing at the runner's Python and Homebrew:

```sh
python tests/smoke/mac_target_smoke.py --host localhost --path /opt/homebrew/bin
```

It installs the helper and hooks into the target user's home, as `devbox env bootstrap` does, and creates and kills only its own `mac-smoke` session. Against your own account, back up the files first as in [Your own account](../install/mac-target.md#your-own-account). To run a checkout's smoke test from a Docker Desktop gateway against the Mac:

```sh
docker compose exec devbox sh -c 'git clone -q https://github.com/cvillarr23/devbox /tmp/devbox-src &&
  python3 /tmp/devbox-src/tests/smoke/mac_target_smoke.py --host mac --path /opt/homebrew/bin'
```

The smoke test installs the checkout's helper. With `auto_bootstrap: true`, the gateway puts its own back on the next connect.

On a real Mac, with the gateway in Docker Desktop and the Mac set up as in [mac-target.md](../install/mac-target.md), check by hand and record the results on #286:

- `devbox env bootstrap mac` succeeds, and `devbox doctor` shows `platform.system: Darwin`, Zellij and Claude Code for the target.
- A new session on **mac** opens a terminal whose shell runs on the Mac (`uname -s` prints `Darwin`), in the chosen folder.
- `claude` in that session is already logged in. If it isn't, the Keychain fallback in mac-target.md fixes it.
- A Claude session shows working, waiting and idle on its card, and devbox notes, messages and `devbox-open` reach the gateway.
- A dev server on the Mac opens through the session's port forward.
- After `docker compose restart`, the session reconnects and its Claude conversation resumes.
