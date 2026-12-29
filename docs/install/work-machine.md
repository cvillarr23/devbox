# Work machine

This profile runs devbox on a work laptop, such as an Apple Silicon MacBook with Docker Desktop, where claude, codex and gh log in with **work** accounts. It differs from the [Docker quickstart](../../README.md#docker-quickstart) in four ways:

- **No build and no clone.** It pulls the released multi-arch image at a pinned tag. You need three files from the release: `compose.work.yaml`, `config/seccomp-docker.json` and `.env.work.example`.
- **Separate logins.** The Compose project is named `devbox-work`, so its volumes never mix with a personal devbox on the same machine:

  | Volume | Path in the container | Holds |
  | --- | --- | --- |
  | `devbox-work_claude` | `~/.claude` | Claude Code login (`.credentials.json`), settings, history |
  | `devbox-work_codex` | `~/.codex` | Codex login (`auth.json`), config |
  | `devbox-work_gh` | `~/.config/gh` | GitHub CLI token |
  | `devbox-work_home` | `/home/devbox` | Everything else in home, including `~/.claude.json` (Claude account and onboarding state), shell files and the Chrome profile |
  | `devbox-work_state` | `/data` | Sessions, notes, the access token |

  The image holds no credentials. Everything above is created at runtime, by you, inside the container.
- **No AppArmor by default.** Docker Desktop's VM has none, so `DEVBOX_APPARMOR_PROFILE` defaults to `unconfined`. The seccomp filter and Codex's sandbox stay on.
- **Nothing personal is required.** Dotfiles, Roo Coder and private repos are all optional ([components](#choosing-components)).

To run sessions natively on the Mac, with the gateway still in Docker Desktop, see [Native Mac target](mac-target.md).

## Install

Install Docker Desktop for Apple Silicon. Then:

```sh
mkdir -p ~/devbox-work/config && cd ~/devbox-work
# The newest release; pin a specific one by setting TAG=v0.x.y instead.
TAG=$(curl -fsSL https://api.github.com/repos/cvillarr23/devbox/releases/latest \
  | sed -n 's/.*"tag_name": *"\([^"]*\)".*/\1/p')
BASE=https://raw.githubusercontent.com/cvillarr23/devbox/$TAG
curl -fsSLo compose.yaml "$BASE/compose.work.yaml"
curl -fsSLo config/seccomp-docker.json "$BASE/config/seccomp-docker.json"
curl -fsSLo .env "$BASE/.env.work.example"
mkdir -p ~/work
sed -i '' "s|^DEVBOX_PROJECTS=.*|DEVBOX_PROJECTS=$HOME/work|" .env
docker compose pull
docker compose up -d
docker compose exec devbox sh -c 'cat /data/access-token; printf "\n"'
```

Open <http://localhost:7680> and enter the token. The browser stays signed in for a year (`DEVBOX_LOGIN_DAYS` in `.env`); print the token again with the same `cat` if you need it. `docker compose exec devbox devbox doctor` should report:

- `platform.machine: aarch64`
- `confinement.seccomp: 2`
- `confinement.apparmor: null`: Docker Desktop's kernel has no AppArmor, so there is no label to read
- `sandbox.supported: true`

Put work repos under `~/work`; they appear at `/workspace`. Docker Desktop shares `/Users` by default and maps file ownership, so the container's UID 1000 can write files you own. If a personal devbox already uses port 7680, set `DEVBOX_HOST_PORT` in `.env`.

**Upgrading:** download the three files again at the new tag, then run `docker compose pull && docker compose up -d`. The volumes, and so the logins, are kept.

## `compose.override.yaml`

Compose reads `compose.override.yaml` next to `compose.yaml` automatically. Use it for mounts. Keep secret values out of it, and mount files instead:

```yaml
services:
  devbox:
    volumes:
      # More project directories (anything under /Users is shared by Docker Desktop).
      - ~/src/team-repos:/workspace/team:rw
      # SSH keys and kubeconfig, read-only, only if a work target needs them.
      - ~/.ssh/work_ed25519:/home/devbox/.ssh/id_ed25519:ro
      - ~/.ssh/work_config:/home/devbox/.ssh/config:ro
      - ~/.kube/work-config:/home/devbox/.kube/config:ro
      # Corporate CA bundle (see below).
      - ~/certs/corp-root.pem:/etc/devbox/ca.pem:ro
      # Cloud credentials for Claude on Bedrock or Vertex (see below).
      - ~/.aws:/home/devbox/.aws:ro
      # - ~/.config/gcloud:/home/devbox/.config/gcloud:ro
      # SSH or Kubernetes targets (README "Environments").
      # - ./environments.yaml:/etc/devbox/environments.yaml:ro
```

To keep SSH keys in a volume rather than a bind mount, add `- ssh:/home/devbox/.ssh` and a top-level `volumes: {ssh: {}}`, then create the keys inside the container.

## Corporate proxy and CA bundle

Set the proxy in `.env` and point `DEVBOX_CA_CERTS` at the mounted CA bundle:

```sh
HTTPS_PROXY=http://proxy.corp.example:3128
HTTP_PROXY=http://proxy.corp.example:3128
NO_PROXY=.corp.example
DEVBOX_CA_CERTS=/etc/devbox/ca.pem
```

The pull itself goes through Docker Desktop's own proxy settings (**Settings → Resources → Proxies**). At startup, devbox passes the proxy and the CA to npm, pip, git, curl, Node, Python, Claude Code and Codex in every session ([details and limits](../reference/configuration.md#corporate-proxy-and-ca-bundle)). The in-container Chrome doesn't trust the extra CA.

## Claude on Bedrock or Vertex

If work uses Claude through a cloud provider, set the provider's variables in `.env`. They are passed through at runtime and never built in:

```sh
# Amazon Bedrock, with ~/.aws mounted read-only
CLAUDE_CODE_USE_BEDROCK=1
AWS_REGION=us-east-1
AWS_PROFILE=work

# Google Vertex AI, with the credentials file mounted
CLAUDE_CODE_USE_VERTEX=1
CLOUD_ML_REGION=us-east5
ANTHROPIC_VERTEX_PROJECT_ID=my-work-project
GOOGLE_APPLICATION_CREDENTIALS=/home/devbox/.config/gcloud/application_default_credentials.json
```

Run `docker compose up -d` after changing `.env`. If `aws sso login` needs a browser, run it on the Mac: the mounted `~/.aws` then carries the session. Claude in Chrome needs a claude.ai login, not a provider ([host Chrome](host-chrome.md)), so set `DEVBOX_CLAUDE_IN_CHROME=0` if you only use a provider.

## Logging in

Do each of these once, in a devbox session terminal (create a session in the dashboard, then open its terminal). The links open in your Mac's browser.

- **Claude Code:**
  1. Run `claude`.
  2. Choose the work account type, either Claude account (Team or Enterprise, including SSO) or Console.
  3. Claude prints a sign-in URL and asks for a code. Open the URL on the Mac and sign in with the work account.
  4. Copy the code the page shows and paste it into the terminal.
  5. `/status` shows the account. To switch later, use `/logout`, then `/login`.
- **Codex:** run `codex login --device-auth`. Open the printed URL on the Mac, enter the one-time code and sign in with the work ChatGPT account. A ChatGPT workspace can turn device codes off. Then fall back to `codex login`:
  1. Open the URL it prints.
  2. When the browser fails to load `http://localhost:1455/auth/callback?...` after sign-in, copy that whole URL from the address bar.
  3. In another local devbox terminal, run `curl '<that URL>'`.

  With `DEVBOX_PUBLIC_URL` set, [`devbox auth-relay`](../guide/secrets.md#loopback-oidc-logins-devbox-auth-relay) can replay the callback instead. Run `codex login status` to check.
- **GitHub CLI:** run `gh auth login --web --git-protocol https`, adding `--hostname github.example.com` for GitHub Enterprise Server. It uses the device flow: open `https://github.com/login/device` on the Mac and enter the code. Then run `gh auth setup-git` so `git push` over HTTPS uses that token.

**Persistence:**

- Logins survive session restarts, `docker compose restart`, `docker compose down` / `up` and image upgrades, because they live in the volumes above.
- `docker compose down -v` deletes every volume. That logs everything out and drops sessions and notes.
- To reset one login, stop devbox and remove that volume, for example `docker compose down && docker volume rm devbox-work_codex && docker compose up -d`.

## Choosing components

Devbox installs only what it needs to run: its own hooks, MCP server, skills plugin and the shell. Everything else is opt-in:

- **Dotfiles: off by default.** No installer runs unless you ask for it. To use a dotfiles checkout, copy it into the projects directory and pick its components with the installer's own flags:

  ```sh
  devbox-setup-home --dotfiles /workspace/dotfiles --dotfiles-arg=--components=none
  devbox-setup-home --dotfiles /workspace/dotfiles --dotfiles-arg=--components=git,shell,skills
  devbox-setup-home --dotfiles /workspace/dotfiles --dotfiles-arg=--components=all --dotfiles-arg=--no-roo-coder
  ```

  Use the `=` form, so the installer's flag isn't read as one of devbox's. Component names are the dotfiles repo's, for example `git shell claude skills devbox-skills devbox-config plugins roo-coder codex cloudflare`. `--components=none` runs the installer but installs nothing.

  Outside a devbox session this also saves the checkout, so Settings → System → Dotfiles shows whether it is up to date and can sync it. That needs a Git clone, not a plain copy; see [Dotfiles](../guide/dotfiles.md).
- **Roo Coder: off.** Only a dotfiles installer installs it. Leave it out with `--no-roo-coder`, or with a `--components` list that doesn't name it.
- **Devbox's skills plugin: on.** To turn it off, set `"enabledPlugins": {"devbox@devbox": false}` in `~/.claude/settings.json`. Devbox keeps your value.
- **Claude in Chrome and Remote Control: on.** To turn either off, set `DEVBOX_CLAUDE_IN_CHROME=0` or `DEVBOX_CLAUDE_REMOTE_CONTROL=0` in `.env`.

With none of these chosen, devbox still serves sessions with claude, codex and gh, which is what a fresh work machine needs.

## Validation

Run the [fresh work Mac checklist](../operations/validation.md#fresh-work-mac) on a new machine. CI runs this profile on `linux/arm64` with a fake proxy and CA. Docker Desktop specifics (no AppArmor, file-sharing ownership) are covered only on a real Mac.
