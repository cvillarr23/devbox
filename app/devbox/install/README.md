# devbox.install

Putting devbox into a home directory and keeping it current:

- `bootstrap`: agent hooks, the MCP server entry, the plugin and skills, `agent-entry`, and the remote helper bundle (`BUNDLE_APP_FILES`, `archive()`).
- `native_install`: the native macOS install that `scripts/install-macos.sh` drives (launchd, CLI wrappers).
- `home_setup`: `devbox-setup-home`, first-run setup of a fresh home (dotfiles, MCP, plugin).
- `dotfiles`: whether the dotfiles checkout is up to date, and its sync. Gateway only.
- `diagnostics`: `devbox doctor` and the helper's `doctor` report.
- `report`: `devbox report` and the dashboard's bug reports, scrubbed with `devbox.redact`.
- `release`: the helper protocol and features, and the installed bundle's hash. The version itself is `devbox.version`, re-exported here.
- `release_gate`: the Kubernetes release gate's snapshot and check Jobs.
- `updates`: checking for and applying new releases.

**May import:** `devbox.ci`, `devbox.messaging`, `devbox.widgets`, `devbox.secrets`, `devbox.store` and `devbox.agents`, and nothing above (see [the package README](../README.md)).

**Launchers:** `app/bootstrap.py` (`bootstrap.py --remove` on a target), `app/native_install.py` (`install-macos.sh`) and `app/release_gate.py` (`python -m release_gate` in the release-gate Jobs) stay at `app/` and run these modules. See [the layout doc](../../../docs/design/layout.md#launchers-paths-that-must-not-move).

**Remote helper bundle:** `bootstrap`, `diagnostics`, `report` and `release` ship to SSH targets. Add any module the helper side imports to `BUNDLE_APP_FILES`.

**Tests:** `tests/unit/install/`: `test_agent_pins.py`, `test_bootstrap.py`, `test_diagnostics.py`, `test_dotfiles.py`, `test_home_setup.py`, `test_native_install.py`, `test_release_gate.py`, `test_report.py`, `test_updates.py`. JS: `tests/web/ui/app/report-model.test.mjs`. Also `tests/repo/` `test_install_macos.py`, `test_release.py`, `test_worker_entrypoint.py`, `test_launchers.py`.

**Docs:** [Dotfiles](../../../docs/guide/dotfiles.md), [Configuration: hooks and bootstrap](../../../docs/reference/configuration.md#hooks-and-bootstrap), [Updates](../../../docs/guide/updates.md#updates), [macOS native](../../../docs/install/macos-native.md), [Operations: releasing and the release gate](../../../docs/operations/README.md#releasing).
