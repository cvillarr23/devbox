# Secrets and logins

## Loopback OIDC logins (`devbox auth-relay`)

CLIs such as `bao login -method=oidc` wait for the browser's redirect on `localhost:8250` inside the session, which a Mac or phone browser can't reach. With `DEVBOX_PUBLIC_URL` set, devbox serves the callback itself at `GET <DEVBOX_PUBLIC_URL>/oidc/callback`, behind the same auth as the rest of the app, and replays it to the session's loopback port:

```bash
devbox auth-relay --port 8250 -- bao login -method=oidc \
  callbackmethod=https callbackhost=devbox.example.com callbackport=443 skip_browser=true
```

The command prints an authorization URL. `auth-relay` registers its `state` with devbox for 5 minutes, then opens the URL in the viewer's browser (`devbox-open --target local`) and waits for the command to exit. When the browser lands on the callback, devbox looks up `state`, makes one `GET /oidc/callback?...` to `127.0.0.1:<registered port>` in that session's environment (through the forward for SSH/Kubernetes targets) and shows "Signed in, you can close this tab".

- `bao` always builds the redirect URI as `<callbackmethod>://<callbackhost>:<callbackport>/oidc/callback`, so the OpenBao OIDC role and the Google OAuth client must allow `https://<public host>:443/oidc/callback`. The path can't be changed.
- Registration is refused unless the URL's `redirect_uri` is this devbox's callback, and for ports below 1024 or ports devbox itself uses. Unknown, expired and already-used `state` values get a 4xx and nothing is replayed.
- With no `DEVBOX_PUBLIC_URL`, `auth-relay` reports why it can't relay and the command keeps running, so the callback URL can still be pasted back by hand.
- `gh auth login --web` needs none of this: it uses the device-code flow.

## Secrets (OpenBao or Vault)

devbox talks to [OpenBao](https://openbao.org) or HashiCorp Vault (self-hosted, Enterprise or HCP) for the [dashboard login](#openbao-login-from-the-dashboard) and [elevated access](#elevated-openbao-access-devbox-bao-elevate). Both servers speak the same HTTP API, and devbox only uses that API, so the choice changes labels, defaults and the CLI the doctor checks. Set it under `[secrets]` in `config.toml`, or on the [Settings page](../reference/configuration.md#settings-page):

```toml
[secrets]
provider = "vault"                          # or "openbao" (the default)
addr = "https://vault.example.com:8200"     # unset with provider = "vault": VAULT_ADDR
namespace = "admin/team-a"                  # Vault Enterprise / HCP; unset: VAULT_NAMESPACE, else BAO_NAMESPACE
oidc_role = "devbox"                        # default admin
oidc_mount = "oidc"                         # auth/<mount>
k8s_role = "devbox"                         # kubernetes auth role for bao-elevate and provider keys
```

- **Older names.** `DEVBOX_BAO_ADDR`, `DEVBOX_BAO_ROLE`, `DEVBOX_BAO_MOUNT` and `DEVBOX_BAO_K8S_ROLE` keep working as aliases of the `DEVBOX_SECRETS_*` variables, so an existing OpenBao install needs no change. `VAULT_ADDR` counts only with `provider = "vault"`, so an OpenBao gateway that happens to have it set never gains a login button.
- **Namespaces.** With `namespace` set, every call devbox makes sends `X-Vault-Namespace`: the OIDC login, the token status, elevation and the `ssh-elevated` KV read. Sessions get `VAULT_NAMESPACE` and `BAO_NAMESPACE`. OpenBao 2.x has namespaces too; the setting works the same with either provider. Leave it empty on Vault Community and on HCP's root namespace.
- **The OIDC role.** Set it up on Vault exactly as on OpenBao: an OIDC auth mount (`vault auth enable oidc`), a role whose `allowed_redirect_uris` includes `<DEVBOX_PUBLIC_URL>/oidc/callback` (and the `:443` form), and the same URI on the IdP's OAuth client. In a namespace, create the mount and role inside it (`vault auth enable -namespace=admin/team-a oidc`).
- **Sessions.** Every session gets `BAO_ADDR` and `VAULT_ADDR` set to the same address, from the gateway's own `BAO_ADDR` or `VAULT_ADDR` when one is set, else `secrets.addr`. A value already in the gateway's environment is never replaced. The token the dashboard stores in `~/.vault-token` is read by both CLIs.
- **Model provider keys.** Settings > Providers can save a pasted provider key to `secret/users/<entity id>/devbox/providers/<id>` and keep only a reference to it. That path needs a templated policy on the login's role ([Model providers](../reference/providers.md#pasted-keys-and-the-personal-path)). It is read with your login, so it stops working when that login expires. In a pod with `secrets.k8s_role` and a service-account token, a key on any other path is read with the pod's service account instead and needs no login. The role's policy must allow `read` on `<mount>/data/<path>`, and any session in that pod can then read the key. Set `secrets.provider_path` to save pasted keys on such a path ([Which login reads a `bao:` key](../reference/providers.md#which-login-reads-a-bao-key)).
- **The CLI.** The image bundles `bao` (MPL-2.0). It does not bundle `vault`, which is BUSL-1.1: install it yourself if you want it in sessions, for example with `brew install hashicorp/tap/vault` on a native Mac (or `brew install openbao` for `bao`), or by mounting a `vault` binary into the container and putting it on `PATH`. devbox works without either CLI. `devbox doctor` checks the provider's CLI (`bao` or `vault`) and says how to get it.

## OpenBao login from the dashboard

With `secrets.addr` (`DEVBOX_BAO_ADDR`) and `DEVBOX_PUBLIC_URL` set, the dashboard shows **Log in to OpenBao** (**Log in to Vault** with `provider = "vault"`) and the token status ("Logged in as …, expires in N min", from `auth/token/lookup-self`, run where the token is stored). No agent or CLI is involved:

1. The button calls `POST /api/bao/login`. The server calls OpenBao's `auth/<mount>/oidc/auth_url` with `role`, `redirect_uri=<DEVBOX_PUBLIC_URL>/oidc/callback` and a fresh random `client_nonce`, remembers the returned `state` with that nonce for 5 minutes, and the browser opens the sign-in URL in a new tab.
2. After sign-in, `/oidc/callback` sees a state this flow minted, removes it (single use), and calls `auth/<mount>/oidc/callback` with `state`, `code` and the nonce. The token is written atomically to `$HOME/.vault-token`, mode 0600, where `bao` in every session finds it. When sessions run on a remote environment (the two-pod layout, where the default environment is the workers pod), the gateway sends the token to that target's helper with the `bao-token` operation, which writes it into the target's home; the gateway keeps no copy, and the token is never in a browser response or a log. `/api/bao` asks the helper to look the token up, so `logged_in` reflects the target's token. A helper without the `bao-token` feature gets a clear error on the page and in the status ("update the target helper (devbox env bootstrap)"); nothing is written silently elsewhere. The page says whether it worked and why not (already used, expired, or OpenBao's error); it never shows the code or token.
3. Any other state goes to `devbox auth-relay` as before.

The OIDC role and the OAuth client must allow `<DEVBOX_PUBLIC_URL>/oidc/callback` (and the `:443` form). OpenBao answers an unregistered redirect URI with an empty URL; the button reports that.

Security: the start route is refused on the Unix socket (which agents and the `devbox` CLI use) and needs an `Origin` header matching the host, a JSON body and the listener's normal auth (Access JWT, or the token on `DEVBOX_TOKEN_PORT`). The callback needs the same auth as the rest of the app, so only the signed-in user's browser completes it. `~/.vault-token` carries the same trust as running `bao login` in a terminal: every session and agent running as that Unix user in the pod can read it.

Every `/oidc/callback` request, for both flows, logs one line: `oidc-callback state=<first 6 chars> flow=bao|relay outcome=<claimed|replayed|unknown|expired|disconnected|failed|write-failed>`. Codes, nonces, tokens and full states are never logged.

## Elevated OpenBao access (`devbox bao-elevate`)

A session normally holds only its kubernetes-auth baseline token. For more, `devbox bao-elevate` asks [bao-broker](https://github.com/cvillarr23/bao-broker), which pushes an ntfy approval request to a phone:

```bash
devbox bao-elevate --reason "rotate the grafana key" --paths secret/grafana/* --ttl 1h
export BAO_TOKEN=$(cat ~/.../sessions/<session>/bao-token)   # the command prints the exact line
devbox bao-elevate --exec -- bao kv get secret/grafana/key   # or run one command with the token
devbox bao-elevate --revoke                                  # revoke early and delete the file
```

1. `POST <addr>/v1/auth/kubernetes/login` with `{role: secrets.k8s_role, jwt: <contents of $DEVBOX_BAO_JWT_FILE>}` gives a baseline token. No CLI is involved. It is held in memory only; `~/.vault-token` is never read or written.
2. `POST $DEVBOX_BAO_BROKER_URL/v1/requests` with `Authorization: Bearer <baseline>`, `X-Devbox-Session` and `{reason, paths, ttl}`.
3. `GET /v1/requests/{id}/wait` is long-polled in 30 s rounds, up to `--timeout` seconds (default 180). Denial, expiry and timeout exit non-zero.
4. The wrapping token is unwrapped against `<addr>`: `BAO_ADDR`, falling back to `VAULT_ADDR` (the other way round with `provider = "vault"`), then `secrets.addr`, then `http://openbao.openbao.svc:8200` for OpenBao. Every call sends `X-Vault-Namespace` when `secrets.namespace` is set. The token is written to `$DEVBOX_STATE_DIR/sessions/<session>/bao-token`, mode 0600. If the unwrap fails, the wrap was used or expired, so the command warns of possible interception and revokes.

`--paths` is informational: the approver sees it, but the token gets the broker's fixed elevated policy.

In a session on a remote target (a workers pod or an SSH target), `bao-elevate` and `ssh-elevated` run on the target, not on the gateway. They read the target's own environment, `config.toml` and service-account token, so set `DEVBOX_BAO_BROKER_URL`, `DEVBOX_BAO_K8S_ROLE` (the role bound to the target's service account), the server address and `DEVBOX_SSH_ELEVATED_PATH` there. The gateway's `[secrets]` settings are not forwarded for them. A target without that configuration, such as an SSH host with no projected service-account token, gets a one-line error.

## Privileged SSH (`devbox ssh-elevated`)

Two tiers keep root on an SSH target behind the same phone approval as `devbox bao-elevate`:

- **Routine:** the mounted key logs in to an unprivileged account. Create it on the target with
  `scripts/setup-ssh-target.sh` (run as root; Linux and macOS):

  ```bash
  sudo scripts/setup-ssh-target.sh --pubkey devbox.pub [--user devbox] [--group systemd-journal]
  ```

  It creates the user if needed: `useradd` with a locked password on Linux; a standard
  (non-admin) account via `sysadminctl` on macOS, added to `com.apple.access_ssh` when Remote
  Login is limited to some users. It writes the key as the account's only `authorized_keys`
  line with `restrict,pty` (no port, agent or X11 forwarding), and refuses a user in `sudo`,
  `wheel`, `admin`, `docker`, `lxd`, `libvirt` or `disk` unless `--allow-privileged`.
  `--group` adds harmless extras, such as `systemd-journal` to read the journal on Linux.
  Re-running replaces the key.
- **Privileged:** the key for an account that can `sudo` lives only in OpenBao, at a KV v2 path
  the session's baseline policy can't read and the broker's elevated policy can. It is never
  mounted:

  ```bash
  devbox ssh-elevated --reason "restart docker" HOST -- sudo systemctl restart docker
  devbox ssh-elevated HOST                       # interactive shell, reusing a current elevation
  devbox ssh-elevated --path secret/x/ssh HOST -- id
  ```

  The key's fields are `id_ed25519` (private key), `known_hosts` (the target's host key) and
  optional `config` (an OpenSSH config that defines `HOST`, for example
  `Host box-admin` / `HostName 192.0.2.10` / `User admin`; without it `HOST` resolves through
  your own `~/.ssh/config`). Store them with
  `bao kv put secret/devbox-admin/ssh id_ed25519=@key known_hosts=@known_hosts config=@config`.
  On the target, authorize the public key with `restrict,pty` too.

How `ssh-elevated` runs:

1. With `--reason` it first asks the broker for an elevated token, exactly as
   `devbox bao-elevate --reason`, with the KV path as the request's `paths`. Without it, it uses
   the session's current elevated token and fails if there is none.
2. The KV v2 secret at `<path>` is read over HTTP with that token (`--path`, else `DEVBOX_SSH_ELEVATED_PATH`): `GET /v1/sys/internal/ui/mounts/<path>` finds the mount, as the CLIs do, then `GET /v1/<mount>/data/<rest>`.
3. The fields go into a fresh `mkdtemp` directory (mode 0700, files 0600) under
   `$XDG_RUNTIME_DIR` when it is writable, otherwise the system temp directory.
4. `ssh -i <dir>/id_ed25519 -o IdentitiesOnly=yes -o UserKnownHostsFile=<dir>/known_hosts
   -o StrictHostKeyChecking=yes -o BatchMode=yes -o ControlPath=none` with forwarding off
   (`-F <dir>/config` when the secret has one; `-t` with no command). The token is not in
   ssh's environment.
5. When ssh exits, or on SIGINT, SIGTERM or SIGHUP, the files are overwritten and removed.
   The exit code is ssh's.

A session that holds an elevated token can still read the key while the token lasts, so keep
`--ttl` short and `devbox bao-elevate --revoke` when finished. The key is only as gated as
everything else the session can reach: a session that can read the cluster's Secrets or an
unprivileged account that can become root bypasses it.

