# devbox.agents

What devbox knows about Claude Code and Codex running in a session's panes:

- `agent_state`: what each pane's hooks report, pending prompts, the spawn and resume records, and a session's status.
- `agent_process`, `proc_info`: finding agent processes (`/proc` on Linux, `sysctl`/`libproc` on macOS).
- `listen_ports`: the TCP ports each session's processes listen on (Linux only).
- `codex_daemon`: Codex thread status from the local app-server socket.
- `pane_input`: typing into a pane safely.
- `prompt_templates`, `prompt_answer`: recognising an agent's prompt on screen and answering it.
- `current_session`: which devbox session a process belongs to.
- `git_status`: the branch, uncommitted work, stashes and worktrees of one checkout, for the Git widget.
- `session_details`: a session's processes and agent details for the dashboard.

**May import:** `devbox.store` and the shared modules directly in `devbox/`, and nothing above (see [the package README](../README.md)).

**Remote helper bundle:** every module ships to SSH targets (`bootstrap.BUNDLE_APP_FILES`). Keep them free of imports that aren't bundled.

**Tests:** `tests/unit/agents/`: `test_agent_process.py`, `test_agent_status.py`, `test_current_session.py`, `test_delegated_answer.py`, `test_git_status.py`, `test_hook_signals.py`, `test_listen_ports.py`, `test_proc_info.py`, `test_prompt_answer.py`, `test_prompts.py`, `test_session_details.py`, `test_usage.py`.

**Docs:** [Configuration: current-session detection](../../../docs/reference/configuration.md#current-session-detection), [Agent versions](../../../docs/reference/configuration.md#agent-versions), [Usage](../../../docs/guide/usage.md), [Agent hooks](../../../docs/reference/hooks.md).
