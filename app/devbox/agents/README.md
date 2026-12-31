# devbox.agents

What devbox knows about Claude Code, Codex and Pi running in a session's panes:

- `harnesses`: the data-only description of each agent harness (label, executable, controls, provider source, lifecycle and delivery channels).
- `lifecycle`: the normalized v1 lifecycle event that the Pi bridge validates and maps to pane state and signals.
- `agent_state`: what each pane's hooks report, pending prompts, the spawn and resume records, and a session's status.
- `agent_process`, `proc_info`: finding agent processes (`/proc` on Linux, `sysctl`/`libproc` on macOS).
- `listen_ports`: the TCP ports each session's processes listen on (Linux only).
- `codex_daemon`: Codex thread status from the local app-server socket.
- `pi_install`: Pi executable and version checks, and the managed extension and bridge versions.
- `pi_models`: Pi's own configured providers and model list, read without credentials.
- `pi_extension.js`: the managed Pi extension loaded with `--extension` by devbox launches and by the `bin/pi` shim for manual Pi; it reports lifecycle events and asks for messages at turn boundaries only inside a devbox session.
- `pane_input`: typing into a pane safely.
- `prompt_templates`, `prompt_answer`: recognising an agent's prompt on screen and answering it.
- `current_session`: which devbox session a process belongs to.
- `git_status`: the branch, uncommitted work, stashes and worktrees of one checkout, for the Git widget.
- `session_details`: a session's processes and agent details for the dashboard.

**May import:** `devbox.store` and the shared modules directly in `devbox/`, and nothing above (see [the package README](../README.md)).

**Remote helper bundle:** every module ships to SSH targets (`bootstrap.BUNDLE_APP_FILES`). Keep them free of imports that aren't bundled.

**Tests:** `tests/unit/agents/`: `test_agent_process.py`, `test_agent_status.py`, `test_current_session.py`, `test_delegated_answer.py`, `test_git_status.py`, `test_harnesses_lifecycle.py`, `test_hook_signals.py`, `test_listen_ports.py`, `test_pi_install_models.py`, `test_pi_state.py`, `test_proc_info.py`, `test_prompt_answer.py`, `test_prompts.py`, `test_session_details.py`, `test_usage.py`.

**Docs:** [Configuration: current-session detection](../../../docs/reference/configuration.md#current-session-detection), [Agent versions](../../../docs/reference/configuration.md#agent-versions), [Usage](../../../docs/guide/usage.md), [Agent hooks](../../../docs/reference/hooks.md).
