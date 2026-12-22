# devbox.agents

What devbox knows about Claude Code and Codex running in a session's panes:

- `agent_process`, `proc_info`: finding agent processes (`/proc` on Linux, `sysctl`/`libproc` on macOS).
- `codex_daemon`: Codex thread status from the local app-server socket.
- `pane_input`: typing into a pane safely.
- `prompt_templates`, `prompt_answer`: recognising an agent's prompt on screen and answering it.
- `current_session`: which devbox session a process belongs to.
- `session_details`: a session's processes and agent details for the dashboard.
- `usage`: token usage and the cost estimate.

**May import:** `devbox.store` only, and nothing above (see [the package README](../README.md)). This is the `store` ⇄ `agents` cycle described in the store README.

**Remote helper bundle:** every module except `session_details` ships to SSH targets (`bootstrap.BUNDLE_APP_FILES`). Keep them free of imports that aren't bundled.

**Tests:** `app/tests/test_agent_process.py`, `test_agent_pins.py`, `test_agent_status.py`, `test_proc_info.py`, `test_prompt_answer.py`, `test_prompts.py`, `test_current_session.py`, `test_session_details.py`, `test_usage.py`. They move to `tests/unit/agents/` with the test move.

**Docs:** [Configuration: current-session detection](../../../docs/configuration.md#current-session-detection), [Agent versions](../../../docs/configuration.md#agent-versions), [Usage](../../../docs/usage.md).
