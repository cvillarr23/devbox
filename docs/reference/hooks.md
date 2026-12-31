# Agent hooks

devbox learns what an agent is doing from its hooks. Claude Code and Codex run a command on each lifecycle event and pass it a JSON payload on stdin. Pi loads a managed devbox extension, which reports normalized lifecycle events to the devbox bridge and asks for messages at turn boundaries; it is loaded with `--extension` from devbox's own tree and is never copied into `~/.pi`, so standalone Pi and Pi's own extension directory stay untouched. Devbox's `pi` shim in the session's `PATH` adds the same extension and bridge environment to a Pi started manually inside a devbox session. This page lists every event each harness offers at the pinned versions, which ones devbox registers, what the payload carries and what devbox does with it.

The versions are the ones the image pins (`CLAUDE_VERSION` and `CODEX_VERSION` in the `Dockerfile`): Claude Code 2.1.358 and Codex 0.180. Pi needs at least 1.12.0, the first release with the extension events devbox uses; devbox neither installs nor upgrades Pi. `tests/repo/test_hooks_doc.py` checks the table below against the hooks bootstrap actually writes, against the event-to-state map in `agents.agent_state` and against the recorded fixtures.

## How hooks are registered

`devbox.install.bootstrap.install_hooks` writes the hooks:

| Install | Claude | Codex |
|---|---|---|
| Image (managed) | `/etc/claude-code/managed-settings.json` | `/etc/codex/requirements.toml` |
| Target or native install (user) | `~/.claude/settings.json` | `~/.codex/hooks.json` |

- **Command:** every hook runs `devbox-status hook --agent <claude|codex>`. Managed hooks run the image's own copy with its Python. User hooks run `/bin/sh ~/.config/devbox/agent-entry devbox-status ...`, so a native install and an SSH helper on one account share one set of hooks.
- **Timeout:** 3 seconds for `SessionEnd` and `Interrupt`, 5 seconds for the rest. A hook that fails or times out never blocks the agent: `devbox-status` always exits 0.
- **Matcher:** only `Notification` has one, `permission_prompt|elicitation_dialog`. Every other event fires for everything.
- **Merging:** bootstrap replaces only hook groups whose command contains `devbox-status`, and keeps the user's own. `bootstrap.py --remove` takes devbox's groups out again. See [Hooks and bootstrap](configuration.md#hooks-and-bootstrap).

## Events

Status: **registered** means devbox installs a hook for the event; offered means the harness fires it but devbox doesn't listen; — means the harness doesn't have it. Pi's events are the normalized lifecycle events in `agents.lifecycle` (session start, turn start, tool start/end, turn end, compaction, model change and session end); devbox installs no hook for them, and [Managed Pi extension](#managed-pi-extension) lists how they map to Pi's extension API.

| Event | Claude 2.1.358 | Codex 0.180 | Fields devbox reads | What devbox does |
|---|---|---|---|---|
| `SessionStart` | **registered** | **registered** | `session_id`, `transcript_path`, `cwd`, `model`, `source` | State `idle`. Clears the pending prompt. Writes the pane record and `resume.json`. Injects the hand-off status, open Needs-me items and unread messages as `additionalContext`, and marks those messages read. |
| `UserPromptSubmit` | **registered** | **registered** | `transcript_path` | State `working`. Clears the pending prompt. Injects unread messages, a Needs-me notice and a context-size notice as `additionalContext`, and marks those messages read. The prompt text is not kept. Counts the prompt in the signals' `turns`, with the idle time since the last `Stop`. |
| `PreToolUse` | **registered** | **registered** | `tool_name`, `tool_input`, `tool_use_id` | State `working`. Adds the tool to the pane's recent tools (name, id and a hash of the input, last 8). A `Skill` call leaves an `agent.skill` counter with the skill's name (`tool_input.skill`) in the session's telemetry spool, for the gateway (see [telemetry](../guide/telemetry.md#agent-fields)). An MCP tool (`mcp__<server>__…`) leaves an `agent.mcp` counter, with the server as `devbox` or `other` only. |
| `PermissionRequest` | **registered** | **registered** | `tool_name`, `tool_input`, `permission_suggestions` | State `waiting`. Writes the pending prompt (permission, question or plan) with the agent's last words from the transcript. Neither harness sends `tool_use_id`, so it comes from the matching `PreToolUse`. Starts the signals' waiting clock (`turns`), stopped by the next `PostToolUse`, `PostToolUseFailure`, prompt or `Stop`. |
| `PostToolUse` | **registered** | **registered** | `tool_name`, `tool_input`, `tool_use_id`, `tool_response` | State `working`. Clears the matching pending prompt and recent tool. Claude's `TodoWrite` and Codex's `update_plan` (`tool_input.plan`: `step` and `status`) are mirrored into the session's todo widget, and their counts go to the signals. A Codex subagent's plan is ignored, and a Codex plan is not mirrored to a gateway whose todo widget doesn't list `codex` as a source. The mirror's gateway calls share a 4-second limit, inside the hook's 5: a slower gateway costs that update, not the hook. A shell call whose output shows a new commit or a new PR is a checkpoint. |
| `PostToolUseFailure` | **registered** | — | `tool_name`, `tool_use_id`, `error`, `is_interrupt` | State `working`. Clears the matching pending prompt and recent tool, as `PostToolUse` does. Counts the failure and keeps the last error, unless the user interrupted the tool. |
| `PostToolBatch` | offered | — | | |
| `PermissionDenied` | **registered** | — | `tool_name`, `tool_use_id` | Auto mode refused the call. State `working`. Drops it from the recent tools. Counts the refusal by tool, apart from failures; the call and the `reason` are not kept. Deny rules, a `PreToolUse` block and the user choosing No don't fire it. |
| `Notification` | **registered** | — | `notification_type` | State `waiting` for `permission_prompt` and `elicitation_dialog`, through the matcher. A `permission_prompt` with no `PermissionRequest` before it describes the newest tool. |
| `Stop` | **registered** | **registered** | `stop_hook_active`, `last_assistant_message` | State `done`. Clears the pending prompt. Blocks the stop once (`decision: block`) when urgent messages are unread or the journal reminder is due, and marks those messages read. Keeps the first line of the agent's last message as the summary. Counts the answer in the signals' `turns` (not again for a `Stop` with `stop_hook_active`) and starts the idle clock. |
| `StopFailure` | **registered** | — | `error` | Fires instead of `Stop` when a turn ends on an API error (rate limit, authentication, server error). State `done`. Clears the pending prompt. Keeps the error type until the next `Stop`. |
| `SubagentStart` | **registered** | **registered** | `agent_id`, `agent_type` | Adds the subagent to the pane's active subagents. State unchanged. |
| `SubagentStop` | **registered** | **registered** | `agent_id` | Fires instead of `Stop` for a subagent. Moves it from active to done and adds its run time. An id that isn't active is ignored. State unchanged. Payload also has `agent_type`, `agent_transcript_path`, `stop_hook_active` and `last_assistant_message`. |
| `PreCompact` | **registered** | **registered** | `trigger` (`manual` or `auto`) | Counts the compaction and keeps when and why. State unchanged. Claude's payload also has `custom_instructions`. Codex's is the common fields and `trigger`. |
| `PostCompact` | offered | offered | | Payload: `trigger`; Claude also sends `compact_summary`. |
| `SessionEnd` | **registered** | **registered** | `reason` | Drops the pane record, its pending prompt and its signals. |
| `Interrupt` | — | **registered** | | State `idle`. Clears the pending prompt. |
| `Setup` | offered | — | | |
| `UserPromptExpansion` | offered | — | | |
| `PreModelSwitch` | offered | — | | |
| `PostModelSwitch` | offered | — | | |
| `TeammateIdle` | offered | — | | |
| `TaskCreated` | offered | — | | |
| `TaskCompleted` | offered | — | | |
| `Elicitation` | offered | — | | |
| `ElicitationResult` | offered | — | | |
| `ConfigChange` | offered | — | | |
| `InstructionsLoaded` | offered | — | | |
| `CwdChanged` | offered | — | | |
| `FileChanged` | offered | — | | |
| `DirectoryAdded` | offered | — | | |
| `WorktreeCreate` | offered | — | | |
| `WorktreeRemove` | offered | — | | |
| `MessageDisplay` | offered | — | | |

The Claude list comes from the 2.1.358 binary; it still names every one of the 33 events that 2.1.289 listed. 2.1.289 keeps them as one array; 2.1.358 only keeps the names in its string table, so an event it added cannot be found by reading the binary. Live payloads of `PostToolBatch`, `MessageDisplay` and `SubagentStop` are recorded (`tests/fixtures/hooks/claude-2.1.358/extra-events.jsonl`). Payload fields of `PostToolUseFailure`, `StopFailure`, `SubagentStart`, `PreCompact` and the other unregistered events come from the binary; no live payload of them is recorded yet. `PermissionDenied` is recorded (`permission-denied-auto.jsonl`). 2.1.358 meets an event name it doesn't know with a "Settings Warning" dialog at startup and skips that entry, so a target whose Claude Code predates a registered event may show it.

Claude 2.1.358 adds fields to most payloads: `scratchpad_dir` on every event, `prompt_id` on every event after `SessionStart`, and `effort`, `model` and `context_window` on the tool events, `Stop` and `SubagentStop`. It also fires `SubagentStop` for the prompt suggestion it generates after a turn: `agent_type` is empty and no `SubagentStart` came before it. devbox ignores a `SubagentStop` whose `agent_id` isn't an active subagent, so the suggestion adds nothing to `signals.subagents`. The suggestion also shows as ghost text in the idle input box, which a screen read can't tell from typed text, so the idle-box check reports it as not empty. Spawned Claude sessions run with `CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION=false` (and image-managed settings set it) so the box stays empty. The Codex list is the set of hook input schemas embedded in the 0.180 binary (`tests/fixtures/hooks/codex-0.180/schemas/`). Codex 0.180's hook configuration also names `PreModelRequest` and `PostModelRequest`, but the binary has no input schema for them, so they are not listed. Codex before 0.180 has no `SubagentStart`, `SubagentStop`, `PreCompact` or `PostCompact`, and ignores a hook registered for an event it doesn't know (checked on 0.160), so devbox registers those events for every Codex.

## Delivery

Every devbox message waits in its recipient's inbox until the agent reads it. Each harness has a delivery adapter (`devbox.messaging.adapters`) that says which channels can put a message in front of its agent, and renders the message for each. `tests/repo/test_hooks_doc.py` checks this table against `adapters.ADAPTERS`.

| Channel | Claude 2.1.358 | Codex 0.180 | Pi 1.12+ | CLI only |
|---|---|---|---|---|
| Inject on prompt | yes | yes | yes | — |
| Inject at session start | yes | yes | yes | — |
| Block stop | yes | yes | yes | — |
| MCP tool | yes | yes | — | — |
| CLI | yes | yes | yes | yes |
| Type into an idle pane | yes | yes | yes | yes |

- **Inject on prompt** and **Inject at session start:** the `UserPromptSubmit` and `SessionStart` hooks return unread messages as `additionalContext` and mark them read. Pi's extension asks the bridge before a turn starts and at session start, and injects the returned text as a hidden custom message.
- **Block stop:** the `Stop` hook blocks once (`decision: block`) while urgent messages are unread. The `reason` carries them, and the agent goes on with its turn. For Pi, the settle boundary holds only for urgent unread messages or the journal reminder, asking Pi to continue the turn with that text as a follow-up message; quiet messages do not hold.
- **MCP tool:** the agent calls the devbox MCP server's `msg_inbox` tool. bootstrap registers the server for Claude and Codex, not Pi.
- **CLI:** the agent runs `devbox-msg inbox --unread`. Any agent that can run a shell has it.
- **Type into an idle pane:** devbox types one line into a pane whose agent sits idle at its prompt. Typing only wakes the agent and never carries the message. The line is the count, the senders (up to 3, then `+N more`) and the kinds, never a body: `1 devbox message from devbox-638 (done)`. When every agent on the pane has inject-on-prompt, nothing follows. Otherwise the line ends with the best pickup channel they all have: `2 devbox messages from devbox-638 (done): run devbox-msg inbox --unread`. A Pi known only from its process (a manual Pi started without the managed extension) is woken this way, through the CLI.

Any agent other than Claude, Codex or Pi, or a pane with no detected agent, gets the CLI-only adapter. The hooks and the CLI render the same message line, `[#12 09:58 from=pm:2 kind=review] …`, from the message envelope (`devbox.messaging.messages.envelope`). The MCP tool returns the stored records as JSON.

The envelope's fields:

| Envelope field | Meaning | Stored as |
|---|---|---|
| `id` | per-inbox sequence; `devbox-msg ack <id>` | `id` |
| `from`, `to` | `{session, pane}` | `from`, `to` |
| `kind` | `question`, `blocker`, `review`, `update`, … | `kind` |
| `urgency` | `wake` (blocks a stop and is typed into an idle pane) or `quiet` | `urgent`, or the kind's default for an old record |
| `body` | the text | `body` |
| `refs` | what it is about: `pr` (`owner/repo#N`), `run` (an Actions run id), `children` (session names) | `refs`, only when set |
| `rollup` | ids of messages in the same inbox that this one folds in, such as the done messages a PM digest rolls up | `rollup`, only when set |
| `sent_at` | epoch seconds | `at` |

A remote target's helper stores `refs` and `rollup` only when it announces the `envelope` feature. For an older helper the gateway leaves them out. Nothing renders `refs` or `rollup` yet.

The Codex column comes from the `*.command.output` schemas in the 0.180 binary (`tests/fixtures/hooks/codex-0.180/schemas/`). The live run recorded in `codex-0.180/deliver.jsonl` confirms it: Codex passed `additionalContext` to the model as a developer message, and after a blocked stop it passed the `reason` back as a user message and continued the turn.

## Managed Pi extension

`devbox.agents.pi_extension` is a single self-contained JavaScript file in devbox's tree. Devbox passes it to Pi with `--extension` at launch and on resume, and devbox's `bin/pi` shim in the session's `PATH` does the same for a manual `pi` started in a devbox session, setting `DEVBOX_PI_BRIDGE` if it is missing. Pi's own extension directory, settings and `auth.json` are never written. The extension activates only when all three devbox markers are present: `DEVBOX_SESSION`, a numeric `ZELLIJ_PANE_ID`, and `DEVBOX_PI_BRIDGE` (the JSON argv of the bridge). It also checks that the process's own argv names the extension file, so nested Pi sessions and subagents stay inert. Without those markers, such as a standalone Pi run, it does nothing. A manual Pi started without the shim (or before it was installed) is still recorded from its process as an idle Pi and woken through the CLI, until it is restarted through the shim.

The extension reports normalized v1 events (`kind`, `session_id`, `cwd`, `transcript_path`, `model`, `provider` and per-kind fields) to `devbox-status pi-event`. That bridge validates the envelope with `agents.lifecycle`, rejects malformed events, and writes the same pane record, `signals.json` and `resume.json` the hooks write. Free text in `error` and `summary` is redacted and bounded like hook signals. Events map to pane state as follows:

| Pi extension event | Lifecycle kind | Pane state | Signals |
|---|---|---|---|
| `session_start` | `session_start` | `idle` | `SessionStart` |
| `agent_start` | `turn_start` | `working` | `UserPromptSubmit` (counts the prompt and idle clock) |
| `tool_execution_start` / `tool_execution_end` | `tool_start` / `tool_end` | `working` | `PostToolUseFailure` when the tool failed, with tool name and error |
| `turn_end` | records the first line of the last assistant message as the summary | — | — |
| `agent_settled` | `turn_end` | `done` (`idle` when aborted) | `Stop` with the summary, unless aborted |
| `session_compact` | `compact` | — | `PreCompact` with the reason |
| `model_select` | `model` | — | updates the resume model |
| `session_shutdown` with reason `quit` | `session_end` | removes the pane record | `SessionEnd` |

The bridge commands are `devbox-status pi-event` and `devbox-status pi-boundary --boundary start|prompt|settle`. A boundary request asks for unread messages for the pane, renders them through Pi's delivery adapter, and acknowledges what it returns before returning it, matching the hooks' ack-before-inject contract. The extension treats any bridge failure or timeout as empty output and never blocks a Pi turn or exit. Pi has no permission prompt, so it never writes a pending prompt record.

Removing the extension is removing the `--extension` argument from the launch and using the real `pi` outside the session's shim: devbox has written nothing into Pi's configuration. A Pi process launched outside devbox (or without the extension) is ordinary Pi and reports nothing to devbox.

## Common payload fields

- **Claude:** `session_id`, `transcript_path`, `cwd`, `hook_event_name`, `prompt_id` (the user turn, not a dialog), `permission_mode` on most events, and `scratchpad_dir`. Tool events from inside a subagent also carry `agent_id` and `agent_type`.
- **Codex:** `session_id`, `transcript_path`, `cwd`, `hook_event_name`, `model` and `permission_mode` on most events, and `turn_id` on turn events. Tool, compaction and prompt events from inside a subagent also carry `agent_id` and `agent_type`. The signals treat such an event as the session's own, whatever `session_id` it carries.

Neither harness puts its own version in the payload. Claude writes it on each transcript line (`version`); Codex writes it in the rollout's first line (`session_meta`, `cli_version`).

## What devbox keeps

Hooks are sensors. They write small per-pane files under `<state>/sessions/<name>/agents/`, never a raw payload, and never the event log (`events.jsonl`): the gateway reads the pane files, locally or through the target helper's status snapshot, and logs events itself. The gateway makes the session folder when the session starts, and a hook never does: one that runs after a kill, such as `SessionEnd`, records nothing and leaves the archived session's folder gone. An agent in a Zellij session that devbox did not start records nothing either.

| File | Content |
|---|---|
| `<pane>.json` | Agent, state and since when, pid, agent `session_id`, `cwd`, `transcript_path`, and `version`: the harness version, read once per conversation from the head of the transcript (at most 64 KiB), or empty until the transcript says. |
| `<pane>.prompt.json` | The pending prompt: question, plan (capped at 64 KiB) or permission (input preview capped at 4 KiB), plus up to 2 KiB of the agent's last words. Strings are capped at 2 KiB. |
| `<pane>.tool.json` | The tools started since the last `PostToolUse`: name, id and a 16-character hash of the input. |
| `<pane>.seq` | A counter that makes each prompt id new. |
| `<pane>.signals.json` | Progress and graph signals for the current agent conversation (below). |
| `../resume.json` | The agent conversation to offer on Reconnect: agent, `session_id`, model, effort, permission mode, cwd. |
| `../activity.json` | When the last hook fired. |

The pane files are removed on `SessionEnd`, or when the agent process is gone.

### Signals

`<pane>.signals.json` holds summaries for progress and graph views (`devbox.hook_signals`). Every string is scrubbed with `devbox.redact` (tokens, keys, email addresses, home directories, non-GitHub hosts) and cut to 200 bytes, and every list is capped, so the file stays small however long the session runs. A new agent conversation (`session_id`) starts it again.

| Field | From | Content |
|---|---|---|
| `subagents` | `SubagentStart`, `SubagentStop` | Active subagents (id, type, start time; at most 16), how many finished, and their total seconds. |
| `compact` | `PreCompact` | The last compaction's time and trigger, and how many there were. |
| `failures` | `PostToolUseFailure` | How many tool calls failed, the last one's tool and first error line, and a count per tool and cause (`by`), both from fixed lists. |
| `refusals` | `PermissionDenied` | How many tool calls auto mode refused, and a count per tool (`by`) from the same fixed list. |
| `checkpoints` | `PostToolUse` | The last 8 commits (`git commit` printing `[branch sha] subject`: the short sha and subject), PRs (`gh pr create` printing the PR's URL), issue writes (`gh issue create` or `gh issue edit` printing the issue's URL) and artifact publishes (an `Artifact` publish whose result has a claude.ai artifact link; the text is `published`, since the link is private). The issue and artifact kinds tick a spike's steps ([attention](../design/attention.md)). |
| `todos` | `PostToolUse` of `TodoWrite` (Claude) or `update_plan` (Codex) | Completed and total items. The items themselves go to the todo widget. |
| `summary` | `Stop` | The first line of the agent's last message. |
| `stop_failure` | `StopFailure` | The error type of a turn that ended on an API error, until the next `Stop`. |

Never kept: prompts, tool inputs other than what's listed above, tool output other than the commit line or the PR URL, and file contents.

What hooks send back:
- `additionalContext` on `SessionStart` and `UserPromptSubmit`: unread messages (marked read as they are injected) and the session's structured state (see `devbox.messaging.hook_context`).
- `decision: block` on `Stop`, once per stop, for urgent unread messages or the journal reminder.

Both come from the pane's delivery adapter (see [Delivery](#delivery)). An agent with no adapter of its own gets no hook output.

## Where signals go

The status hub (`devbox.runtime.status_hub`) reads each agent's signals once a second, with its state: from the pane files for a local session, or from the target helper's status snapshot (the `signals` helper feature). It does two things with them:

- **Tree node:** each entry in the node's `agents` carries `version` and `signals` (the fields above, without `session_id`; `null` when there are none). The PM page's tree stream and anything built on the nodes get them.
- **Event log:** what changed since the last tick is appended to the session's own `events.jsonl`: `subagent` (started or stopped), `compact`, `checkpoint`, `summary` and `stop_failure` records, each naming its pane. Tool failures stay a count on the node, with no record per failure. None of these go to the PM digest. See the record fields in `devbox.store.events`.

## Fixtures

`tests/fixtures/hooks/` holds recorded payloads that the prompt-capture tests replay. Claude Code 2.1.358 payloads were recorded from a live session (verified); the dialog screens that could not be re-recorded are carried over from 2.1.289 and listed in the fixtures README. The Codex 0.160 payloads are written by hand to match the binary's schemas (unverified). The Codex 0.180 plan, compaction and delivery payloads were captured from the real binary driven by a local mock model server, so no Codex login was involved; its subagent payloads are written by hand (unverified). `codex-0.180/schemas/` also holds the hook output schemas, which the adapter tests check devbox's Codex output against. `tests/unit/messaging/fake_agent.py` replays a flow through `devbox-status hook` as a harness would. The [fixtures README](../../tests/fixtures/hooks/README.md) lists each flow.
