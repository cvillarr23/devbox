# devbox.secrets

OpenBao/Vault access for sessions, and the gateway's GitHub login:

- `secrets_config`: the `[secrets]` settings (address, namespace, headers, label).
- `vault_token`: reading and writing a session's token file.
- `bao_login`: the dashboard's OIDC login flow.
- `gh_login`: the dashboard's GitHub login, which drives `gh auth login --web` on the gateway.
- `gh_targets`: the environments that receive the dashboard's GitHub login, remembered for the next login and logout.
- `gh_token`: gh's status, a token handed in and logout on the host it runs on, for `gh_login` and the helper's `gh-token` operation.
- `key_ref`: provider key references resolved and checked, and a pasted key saved to the user's own path or the Keychain; also the helper's `provider-key` operation.
- `service_login`: the pod's own Kubernetes login, held in memory, that `key_ref` reads keys outside the personal path with.
- `keychain`: the macOS Keychain through the `security` command.
- `auth_relay`: the loopback OIDC relay behind `devbox auth-relay`.
- `bao_elevate`: `devbox bao-elevate`, short-lived elevated tokens.
- `ssh_elevated`: `devbox ssh-elevated`, privileged SSH with an elevated secret.

**May import:** `devbox.store` and `devbox.agents`, and nothing above them (see [the package README](../README.md)). `secrets_config` reads `devbox.store.settings_registry`.

**Remote helper bundle:** `vault_token`, `gh_token`, `secrets_config`, `key_ref`, `service_login`, `keychain`, `bao_elevate` and `ssh_elevated` ship to SSH targets (`bootstrap.BUNDLE_APP_FILES`). Keep them free of imports that aren't bundled.

**Tests:** `tests/unit/secrets/`: `test_auth_relay.py`, `test_bao_elevate.py`, `test_bao_login.py`, `test_gh_login.py`, `test_key_ref.py`, `test_keychain.py`, `test_service_login.py`, `test_ssh_elevated.py`, `test_vault_dev.py`.

**Docs:** [Configuration: secrets, OpenBao login, bao-elevate, ssh-elevated](../../../docs/guide/secrets.md#secrets-openbao-or-vault), [Model providers](../../../docs/reference/providers.md).
