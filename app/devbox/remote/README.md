# devbox.remote

The helper that runs sessions on an SSH target. The gateway starts `~/.local/share/devbox/remote.py` over SSH (or `kubectl exec`) for:

- `rpc`: the JSON-lines control channel (`hello`, `snapshot`, `spawn`, `kill`, `doctor`, ...);
- `attach`: a session's terminal, which joins or starts its zellij;
- `forward`: one TCP port forward.

`app/remote.py` is a launcher that runs `devbox.remote.remote`. It stays at the bundle root because the gateway calls it by that path. `app/remote_install.py` belongs here too, but stays a self-contained file at `app/`: `bootstrap.bootstrap()` sends its text to the target, where it unpacks the bundle and installs the hooks. It unpacks into a temporary directory beside the helper and renames that into place, so an upgrade never exposes a partial tree.

**May import:** every package below it (`runtime`, `install`, `ci`, `messaging`, `widgets`, `secrets`, `store`, `agents`), and nothing above (see [the package README](../README.md)). Everything it imports must be in the helper bundle (`BUNDLE_APP_FILES` in `devbox/install/bootstrap.py`).

**Tests:** `tests/unit/remote/`: `test_attach_missing_cwd.py`, `test_remote_state.py`, `test_remote_upload.py`, `test_target_archive.py`. Also `tests/smoke/` `mac_target_smoke.py`.

**Docs:** [Mac target](../../../docs/install/mac-target.md), [Work machine](../../../docs/install/work-machine.md), [Design: session runtime](../../../docs/design/session-runtime.md).
