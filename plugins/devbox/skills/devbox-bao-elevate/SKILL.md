---
name: devbox-bao-elevate
description: Request short-lived, phone-approved elevated OpenBao access for the current devbox session (devbox bao-elevate). Use when a bao/vault command fails with permission denied on a secret outside your baseline, or the user asks for elevated or broader bao access.
---

# Elevated OpenBao access

Your baseline token only covers this devbox's own secrets. Ask for more only when a task needs it, say why, and expect the user to approve on their phone.

```bash
devbox bao-elevate --reason "why you need it" [--paths secret/foo/*] [--ttl 1h|8h]
devbox bao-elevate --exec -- bao kv get secret/foo/bar   # run with the token
devbox bao-elevate --revoke                               # when finished
```

- It waits up to 3 minutes. Denied, expired or timed out exits non-zero: don't retry in a loop (3 requests per session per hour); ask the user.
- The token goes to a session-local file, never `~/.vault-token`. Prefer `--exec`; otherwise use the printed `BAO_TOKEN=$(cat FILE)`. Never print or paste the token.
- Revoke when done. `--paths` is shown to the approver but doesn't narrow the token.
- "not configured" means `DEVBOX_BAO_BROKER_URL` is unset here; tell the user rather than working around it.
