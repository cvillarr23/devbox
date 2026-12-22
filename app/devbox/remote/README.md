# devbox.remote

The helper that runs sessions on an SSH target. The gateway starts `~/.local/share/devbox/remote.py` over SSH (or `kubectl exec`) for:

- `rpc`: the JSON-lines control channel (`hello`, `snapshot`, `spawn`, `kill`, `doctor`, ...);
- `attach`: a session's terminal, which joins or starts its zellij;
- `forward`: one TCP port forward.

`app/remote.py` is a launcher that runs `devbox.remote.remote`. It stays at the bundle root because the gateway calls it by that path. `app/remote_install.py` belongs here too, but stays a self-contained file at `app/`: `bootstrap.bootstrap()` sends its text to the target, where it unpacks the bundle and installs the hooks.

**May import:** every package below it (`runtime`, `install`, `messaging`, `secrets`, `store`, `agents`), and nothing above (see [the package README](../README.md)). Everything it imports must be in the helper bundle (`BUNDLE_APP_FILES` in `devbox/install/bootstrap.py`).

**Tests:** `app/tests/test_remote_state.py`, `test_attach_missing_cwd.py`, `tests/mac_target_smoke.py`. They move to `tests/unit/remote/` and `tests/smoke/` with the test move.

**Docs:** [Mac target](../../../docs/mac-target.md), [Work machine](../../../docs/work-machine.md), [Design: session runtime](../../../docs/design/session-runtime.md).
