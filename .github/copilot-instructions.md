# Copilot review instructions

Devbox runs Claude and Codex sessions in Zellij behind ttyd. Its parts:

- **Gateway** (`app/devbox/gateway/server.py`, launched by `app/server.py`): aiohttp on one asyncio event loop. It serves the dashboard and the HTTP and Unix-socket APIs.
- **Runtime** (`app/devbox/runtime/runtime.py`): spawns, kills and polls sessions, and owns `rt.lock`.
- **Store** (`app/devbox/store/devbox_store.py`, `app/devbox/agents/agent_state.py`, `app/devbox/widgets/widgets.py`, `app/devbox/widgets/journal.py`, `app/devbox/widgets/needs.py`): versioned session state on disk.
- **Remote helper**: a bundle of `app/` files run on SSH and Kubernetes targets.
- **Web UI** (`app/web/`): Preact and htm, no build step.

Path rules for `app/web/**`, `scripts/**` and `.github/workflows/**` are in `.github/instructions/`.

## How to comment

- Report a defect only when you can name a concrete failure: the inputs or interleaving and the wrong result. Past comments that held up all read this way.
- Give one comment per defect. When the same defect appears elsewhere, list the other places in that comment.
- Rank correctness, data loss and security above everything else.

## Bug classes this repo has shipped

Check every diff for these. Each class names the PRs where Copilot caught it.

### Concurrency and versions

- **Missing version checks.** A write built from an earlier read must send the version it read: `base_v` per item, `base_rev` for a list, `base_version` for notes. Otherwise it silently overwrites a concurrent edit. Whole-list or notes replacement must require the version. A deleted ID must not come back at version 1. (#380, #385, #388, #390)
- **Check-then-act across an await.** A server-side existence check, save and reload must run under `rt.lock`. A read-modify-write of a config file needs a lock that covers the whole transaction. Two concurrent creates must not both succeed. (#381, #389, #430)
- **Lookup-then-upsert by two writers.** When an agent and a watcher both write, the dedupe lookup and the append must be one store operation under the session lock. (#396)
- **Dict iteration across an await.** Iterate over a snapshot (`list(...)`) of `rt.sessions` or any dict that spawn or kill can change. (#424)

### Kill, cleanup and partial failure

- **Best-effort steps must not abort a kill.** Remote mirroring, hand-up of needs and ancestor lookup can raise or time out. Finish all local re-parenting, archiving and saving first. Then do the remote steps best-effort, with a bounded total wait under the relay's 90-second deadline. (#383, #384, #390)
- **Partial multi-session writes.** When an update spans sessions and fails partway, the error must name what already committed and which session failed. This applies to transport errors (`OSError`, timeouts) as well as conflicts. A multi-op patch to one session must commit once. (#380, #390)
- **Rollback must undo remote side effects.** For example, a worktree created on a target must be cleaned up through that target's helper. (#389)

### Remote helper parity

- **Bundle.** A module imported on the agent side (CLI, MCP server, anything they import) must be listed in `BUNDLE_APP_FILES` in `app/devbox/install/bootstrap.py`. Otherwise every remote `devbox` command fails with `ModuleNotFoundError`. (#380, #385, #396)
- **Codex skills.** A new skill under `plugins/devbox/skills/` must be added to `SKILLS` in `app/devbox/install/bootstrap.py`. Otherwise Codex never installs it. (#385, #396)
- **Settings reach the helper.** A setting resolved on the gateway (secrets address and namespace, provider) is invisible on a target unless the request forwards it. (#366)
- **Capabilities.** New semantics on an existing request need a new capability name. An old helper that advertises the old capability will ignore the new field. (#438)
- **Python 3.10 on targets.** For example, `datetime.fromisoformat` rejects a trailing `Z` before 3.11. (#396)
- **Bound to the original target.** Kill, cleanup, token writes and worktree spawns for a session use the target recorded on that session, not the environment's current config after a retarget. (#381, #389)
- **Transport failure is not absence.** A nonzero SSH or kubectl exit must not be reported as "missing" or "needs bootstrap". Check prerequisites (Zellij, Python version) separately from the helper. (#381, #389, #395)

### Gateway loop and polling

- **No blocking work on the event loop.** Flag quadratic loops, or one synchronous metadata read per node per session, in a request handler or the hub tick. Reject oversized input before expensive work. (#383, #390)
- **No serial remote awaits inside `Runtime.poll`.** One slow PR fetch or remote notice must not stall status, nudges and relays. Bound concurrency and total time. Publish partial results. Rotate work so retries cannot starve healthy items. (#383, #424)
- **Failed fetches keep the last known state.** A failure must not delete a badge or summary. (#424)

### Identity and encoding

- **GitHub refs.** Compare `owner/repo#N` case-insensitively and dedupe within one command. Match by number only for an unqualified `#N`. (#396, #424)
- **Session names are reused** after a kill. Bind notices and parent links to the session UID, not the name. (#383, #388)
- **Encode at boundaries.** JSON-encode status files, because they may contain multiline diagnostics. Percent-encode URL paths. Override inherited environment variables even when the resolved value is empty. (#357, #365)

### Tests

- **Isolate the user's machine.** Tests must not read the real `~/.config/devbox/*.toml` or bind the real `DEVBOX_SOCKET`. They must not mutate fixed paths or accounts on a reused external server. (#366, #380, #413)
- **Assert the fix.** A regression test must fail on the old code. Flag an assertion that the pre-change code also passes. (#390, #419)

### Docs and skills

- Claims in `docs/`, `README.md`, skills and user-facing strings must match the code: entry points, registrations, defaults, what a command does. (#413, #444)

## Skip

- Style, naming and formatting that the surrounding code already settles. Restructuring a working function for taste.
- A trade-off already answered in a PR reply or a code comment. Do not raise it again in a later round.
- Scope the PR body or a reply defers to a named issue.
- "Add more tests" or "add a smoke test" with no failing scenario.
- Hypothetical inputs the code's validators already reject.
