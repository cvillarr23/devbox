# Desktop app spike (throwaway)

Measures candidate terminal stacks for the desktop app against a real devbox gateway. Never merged.

- `page/`: the xterm.js page and the benchmark, shared by the Tauri and Electron hosts.
- `tauri-xterm/`: Tauri 2, with a Rust core that owns the websockets.
- `electron/`: the same page in Electron, plus the dashboard's own terminal page as the baseline.
- `native/`: a gpui window with alacritty_terminal.
- `update/`: a small Mac app in two versions, to see what survives an update signed ad hoc or with one's own certificate.
- `kit/`: the runner. It asks for the gateway and token, creates scratch sessions, runs each candidate,
  samples CPU and memory, kills the sessions and writes `results.json`.
- `dev/gateway.sh`: a throwaway local gateway for testing the kit.

A host reads one JSON line on stdin (gateway, token, session slots, renderer) and prints one JSON object per
line on stdout. The token is never an argument, a file or part of the results.
