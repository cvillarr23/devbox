# devbox.secrets

OpenBao/Vault access for sessions:

- `secrets_config`: the `[secrets]` settings (address, namespace, headers, label).
- `vault_token`: reading and writing a session's token file.
- `bao_login`: the dashboard's OIDC login flow.
- `auth_relay`: the loopback OIDC relay behind `devbox auth-relay`.
- `bao_elevate`: `devbox bao-elevate`, short-lived elevated tokens.
- `ssh_elevated`: `devbox ssh-elevated`, privileged SSH with an elevated secret.

**May import:** `devbox.store` and `devbox.agents`, and nothing above them (see [the package README](../README.md)). Until `store` moves, that means the flat `devbox_store`, `settings_registry` and `user_config` modules.

**Remote helper bundle:** `vault_token` and `secrets_config` ship to SSH targets (`bootstrap.BUNDLE_APP_FILES`). Keep them free of imports that aren't bundled.

**Tests:** `app/tests/test_auth_relay.py`, `test_bao_login.py`, `test_bao_elevate.py`, `test_ssh_elevated.py`, `test_vault_dev.py`. They move to `tests/unit/secrets/` with the test move.

**Docs:** [Configuration: secrets, OpenBao login, bao-elevate, ssh-elevated](../../../docs/configuration.md#secrets-openbao-or-vault).
