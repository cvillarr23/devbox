---
name: devbox-bao-elevate
description: Request short-lived, phone-approved elevated OpenBao or Vault access for the current devbox session (devbox bao-elevate), and run privileged SSH commands with a key kept in OpenBao or Vault (devbox ssh-elevated). Use when a bao/vault command fails with permission denied on a secret outside your baseline, the user asks for elevated or broader bao access, or a command on an SSH host needs sudo/root that the mounted key's account doesn't have.
---

# Elevated OpenBao or Vault access

Your baseline token only covers this devbox's own secrets. Ask for more only when a task needs it, say why, and expect the user to approve on their phone.

```bash
devbox bao-elevate --reason "why you need it" [--paths secret/foo/*] [--ttl 1h|8h]
devbox bao-elevate --exec -- bao kv get secret/foo/bar   # run with the token (`vault kv get` on Vault)
devbox bao-elevate --revoke                               # when finished
```

- It waits up to 3 minutes. Denied, expired or timed out exits non-zero: don't retry in a loop (3 requests per session per hour); ask the user.
- The token goes to a session-local file, never `~/.vault-token`. Prefer `--exec`; otherwise use the printed `BAO_TOKEN=$(cat FILE)`. Never print or paste the token.
- Revoke when done. `--paths` is shown to the approver but doesn't narrow the token.
- "not configured" means `DEVBOX_BAO_BROKER_URL` is unset here; tell the user rather than working around it.

## Privileged SSH

The mounted SSH key logs in to an unprivileged account. For sudo/root on a host, run the one command through the key in OpenBao or Vault, never by asking for or copying the key:

```bash
devbox ssh-elevated --reason "why" HOST -- sudo systemctl restart foo   # elevates, then runs
devbox ssh-elevated HOST -- sudo journalctl -u foo -n 50                # reuses a current elevation
```

- `HOST` is the privileged alias the user configured (for example `cvill-server-admin`). "not configured" means `DEVBOX_SSH_ELEVATED_PATH` is unset; tell the user.
- The key exists only in a temp dir for that one ssh run. Don't try to read it, save it or forward through it.
