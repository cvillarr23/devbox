# Hook payload fixtures

Test data for pending-prompt capture (`devbox_store`) and the dialog templates
(`prompt_templates`). Each `<flow>.jsonl` holds one hook payload per line, in
the order the agent sent them. Local paths are replaced with `/home/user/...`.
Nothing else in the payloads was changed. Which events devbox registers, and
what it does with each, is in [docs/reference/hooks.md](../../../docs/reference/hooks.md).

## Claude Code 2.1.289 (`claude-2.1.289/`): verified

These were recorded from a real interactive session. A hook saved every payload
for SessionStart, UserPromptSubmit, Pre/PostToolUse, PostToolUseFailure,
PermissionRequest, Notification, Stop and SessionEnd. `screens/` holds the
terminal text at each dialog, captured at 140x50. The `*-narrow` screens are
the same dialogs re-wrapped by hand to 50 columns (not recorded from a live
session); they cover signatures and labels that wrap across lines.

| Flow | Events | Notes |
|---|---|---|
| `permission-allow` | PreToolUse → PermissionRequest → Notification `permission_prompt` → PostToolUse → Stop | `1` answers. PermissionRequest has no `tool_use_id`. |
| `permission-deny` | PreToolUse → PermissionRequest → Notification, then nothing until the next UserPromptSubmit | `3. No` fires **no hook at all**: no Stop, no PostToolUseFailure. |
| `permission-deny-note` | … → PreToolUse of the agent's next attempt → PermissionRequest → … → PostToolUse | Down, Down, Tab turns row 3 into "No, and tell Claude what to do differently". The typed text replaces the label, and Enter sends it. |
| `question-single` | PreToolUse → PermissionRequest → Notification → PostToolUse → Stop | The option digit answers at once. `tool_response.answers` maps question to label. |
| `question-multi` | same | Two questions, the first multi-select: digits toggle `[✔]`, Tab moves on. The second is answered with "Type something": its digit, then text, then Enter. The review tab lists every answer, then `1` submits. A multi-select answer is the labels joined with ", ". |
| `plan-feedback-approve` | ExitPlanMode PermissionRequest; feedback (`3`, text, Enter) fires no PostToolUse; the revised plan's PreToolUse follows; `2` approves → PostToolUse | |
| `session-start`, `session-end` | one event each | |

Other observations:
- Notification `permission_prompt` arrives about 6 seconds after PermissionRequest.
- The "always allow" row's label depends on the rule: "Yes, and always allow access to DIR from this project" or "Yes, and don't ask again for: python3 *". Templates match it by prefix.
- File tools ask "Do you want to create NAME?" (`screens/claude-permission-write.txt`), not "Do you want to proceed?".
- The folder-trust dialog (`screens/claude-trust.txt`) fires no hook. Its cursor starts on "No, exit", and its rows have no digits.
- An idle agent (`screens/claude-idle.txt`) shows an empty input box between two rules, with a placeholder: `❯ Try "…"`. Idle input is typed only when that box is on screen and no dialog is.
- Text plus Enter typed while a dialog is open goes to the dialog, and Enter confirms the highlighted row. This is why delivery checks the screen before every step.
- `transcript-question.jsonl` is an excerpt of the session transcript, from the user's message to the AskUserQuestion call. The agent's text before a prompt is a separate `assistant` entry with a `text` block.

## Codex CLI 0.160 (`codex-0.160/`): unverified

No authenticated Codex session was available when these were made, so no live
payload was recorded. `schemas/` holds the hook input JSON Schemas embedded in
the 0.160 binary (titled `<event>.command.input`). `permission.jsonl` and
`input.jsonl` were written by hand to match them. A test checks every line
against its schema's required and allowed fields.

What the schemas show:
- PermissionRequest has `tool_name`, `tool_input` and `turn_id`, with **no** `tool_use_id` and no permission suggestions. PreToolUse and PostToolUse do have `tool_use_id`.
- Codex has no Notification event.
- Stop carries `last_assistant_message`.

Still unverified:
- The `tool_name` Codex reports for shell commands. The fixtures use `Bash`.
- The approval dialog's row order and keys. Templates match the labels found in the binary ("Yes, just this once", "Yes, and don't ask again …", "No, and tell Codex what to do differently") under the headings "Would you like to run the following command?" and "… make the following edits?". Delivery presses only the digit shown next to the label on screen, so a wrong guess refuses the answer instead of typing the wrong key.
- The Codex rollout transcript format used for `context`.

## Codex CLI 0.180 (`codex-0.180/`): schemas from the binary, two flows

No authenticated Codex session was available, so no payload from a logged-in session was recorded. `schemas/` holds the hook input JSON Schemas embedded in the 0.180.0 binary (`@openai/codex@0.180.0-linux-x64`), extracted the same way as the 0.160 set. The binary has no input schema for `PreModelRequest` or `PostModelRequest`, so those are not here. `tests/repo/test_hooks_doc.py` checks every line of both flows against these schemas.

| Flow | Source | Events |
|---|---|---|
| `plan-compact` | The real 0.180.0 binary, run with `codex exec` against a local mock Responses server that answered with an `update_plan` call and reported enough token usage to force an auto-compaction. Hook commands dumped their stdin. No login or network. Only paths were changed. | SessionStart → UserPromptSubmit → PreToolUse → PostToolUse (`update_plan`) → PreCompact → PostCompact → SessionStart (`source: compact`) → Stop → SessionEnd |
| `subagent` | Written by hand to match the schemas (unverified). The mock could not drive a subagent. | SubagentStart → PostToolUse (`update_plan` from inside the subagent, carrying `agent_id`) → SubagentStop |
| `deliver` | The real 0.180.0 binary, run with `codex exec` against a local mock Responses server, with the managed hooks running this repo's `devbox-status hook --agent codex` on a scratch state dir. One message was in the inbox before start, one arrived after SessionStart, and an urgent one arrived while the model answered. No login or network. Only paths were changed. | SessionStart → UserPromptSubmit → Stop (blocked) → Stop (`stop_hook_active: true`) → SessionEnd |

`schemas/` also holds the hook output schemas from the same binary (titled `<event>.command.output`, saved as `<event>.output.json`). `tests/unit/messaging/test_adapters.py` checks devbox's Codex hook output against them.

What the real payloads show:
- `update_plan` reaches `PreToolUse` and `PostToolUse` with `tool_name: "update_plan"`, `tool_input: {explanation?, plan: [{step, status}]}` (`status` is `pending`, `in_progress` or `completed`) and `tool_response: "Plan updated"`.
- `PreCompact` and `PostCompact` carry `trigger` (`auto` here) and `turn_id`, with no `compact_summary` or `custom_instructions`. A `SessionStart` with `source: "compact"` follows.
- In the `deliver` run, the model's next request carried each `additionalContext` (SessionStart's and UserPromptSubmit's) as a `developer` message. After the blocked Stop, Codex sent the `reason` back as a `user` message wrapped in `<hook_prompt hook_run_id="stop:…">`, ran another turn, then fired Stop again with `stop_hook_active: true`.
- A hook in the user's `hooks.json` runs only once it is trusted. A new event shows as a hook to review, in 0.160 as in 0.180. Managed hooks (`requirements.toml`) need no review.

Still unverified:
- The `session_id` a subagent's own tool events carry. `hook_signals` doesn't depend on it.
- The `PostToolUse` of an `update_plan` call that fails or is refused in Plan mode.
