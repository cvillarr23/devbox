# devbox.install

Putting devbox into a home directory and keeping it current:

- `bootstrap`: agent hooks, the MCP server entry, the plugin and skills, `agent-entry`, and the remote helper bundle (`BUNDLE_APP_FILES`, `archive()`).
- `native_install`: the native macOS install that `scripts/install-macos.sh` drives (launchd, CLI wrappers).
- `home_setup`: `devbox-setup-home`, first-run setup of a fresh home (dotfiles, MCP, plugin).
- `diagnostics`: `devbox doctor` and the helper's `doctor` report.
- `release`: the release version and the helper protocol and features.
- `release_gate`: the Kubernetes release gate's snapshot and check Jobs.
- `updates`: checking for and applying new releases.

**May import:** `devbox.messaging`, `devbox.secrets`, `devbox.store` and `devbox.agents`, and nothing above (see [the package README](../README.md)).

**Launchers:** `app/bootstrap.py` (`bootstrap.py --remove` on a target), `app/native_install.py` (`install-macos.sh`) and `app/release_gate.py` (`python -m release_gate` in the release-gate Jobs) stay at `app/` and run these modules. See [the layout doc](../../../docs/design/layout.md#launchers-paths-that-must-not-move).

**Remote helper bundle:** `bootstrap`, `diagnostics` and `release` ship to SSH targets. Add any module the helper side imports to `BUNDLE_APP_FILES`.

**Tests:** `tests/test_bootstrap.py`, `test_native_install.py`, `test_install_macos.py`, `test_home_setup.py`, `test_diagnostics.py`, `test_release.py`, `test_worker_entrypoint.py`, and `app/tests/test_release_gate.py`, `test_updates.py`. They move to `tests/unit/install/` and `tests/repo/` with the test move.

**Docs:** [Configuration: hooks and bootstrap](../../../docs/configuration.md#hooks-and-bootstrap), [Updates](../../../docs/configuration.md#updates), [macOS native](../../../docs/macos-native.md), [Operations: releasing and the release gate](../../../docs/operations.md#releasing).
