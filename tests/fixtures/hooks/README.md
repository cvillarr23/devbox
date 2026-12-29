# Hook payload fixtures

Test data for pending-prompt capture (`devbox_store`) and the dialog templates
(`prompt_templates`). Each `<flow>.jsonl` holds one hook payload per line, in
the order the agent sent them. Local paths are replaced with `/home/user/...`.
Nothing else in the payloads was changed. Which events devbox registers, and
what it does with each, is in [docs/reference/hooks.md](../../../docs/reference/hooks.md).

## Claude Code 2.1.358 (`claude-2.1.358/`): verified

These were recorded from a real interactive session on 2.1.358 (`--model haiku --permission-mode default`; a
session with no mode starts in auto mode on this version). The terminal was 140x50, rendered by a terminal
emulator, in a throwaway home directory. A hook saved every payload for the events below. `screens/` holds the
terminal text at each dialog. Local paths became `/home/user/...`. In the screens, runs of three or more blank
lines were cut to one, and the "always allow" row, which wrapped at the long recording path, was joined back
into one line. In the payloads nothing else was changed.

The flows keep only the events 2.1.289 recorded: SessionStart, UserPromptSubmit, Pre/PostToolUse,
PermissionRequest, Notification, Stop and SessionEnd. `extra-events.jsonl` holds the events the same session
fired that devbox doesn't register: PostToolBatch, MessageDisplay and SubagentStop.

| Flow | Events | Notes |
|---|---|---|
| `permission-allow` | PreToolUse → PermissionRequest → Notification `permission_prompt` → PostToolUse → Stop | `1` answers. PermissionRequest has no `tool_use_id`. |
| `permission-deny` | PreToolUse → PermissionRequest → Notification, then nothing until the next UserPromptSubmit | `4. No` fires **no hook at all**: no Stop, no PostToolUseFailure. |
| `permission-denied-auto` | SessionStart → UserPromptSubmit → PreToolUse → PermissionDenied → Stop | Recorded on its own, with `--permission-mode auto` against the mock provider, whose reply to the auto mode check can't be parsed: auto mode refuses the call and `reason` says it could not evaluate it. A `deny` rule on the same command, in `default` mode, fired no PermissionDenied and no PostToolUseFailure. |
| `permission-deny-note` | … → PreToolUse of the agent's next attempt → PermissionRequest → … → PostToolUse | Down ×3, Tab turns row 4 into "No, and tell Claude what to do differently". The typed text replaces the label, and Enter sends it. |
| `question-single` | PreToolUse → PermissionRequest → Notification → PostToolUse → Stop | The option digit answers at once. `tool_response.answers` maps question to label. |
| `question-multi` | same | Two questions, the first multi-select: digits toggle `[✔]`, Tab moves on. The second is answered with "Type something": its digit, then text, then Enter. The submit tab lists every answer, then `1` submits. A multi-select answer is the labels joined with ", ". |
| `plan-feedback-approve` | ExitPlanMode PermissionRequest; feedback (`3`, text, Enter) fires no PostToolUse; the revised plan's PreToolUse follows; `2` approves → PostToolUse | The flow ends at the approving PostToolUse. |
| `session-start`, `session-end` | one event each | |

What changed from 2.1.289 (the recorded files differ from the old ones in these ways):
- The permission dialog has a fourth row, "Yes, and switch to auto mode · auto mode handles these prompts for you", so "No" is row 4. A file dialog has three rows, and its second row is "Yes, and switch to accept edits (…)".
- The folder-trust dialog is headed "Trust this folder?", not "Quick safety check".
- The multi-question review has no "Review your answers" heading. A tab strip (`Ask  Fruits ✔   Size ✔   Submit`) is followed by one `Header:  answer` line per question, keyed by the question's header, then `1. Submit answers` and `2. Cancel`.
- The plan dialog reads "Would you like to proceed?" with "Yes, and use auto mode", "Yes, manually approve edits" and "Tell Claude what to change". The text typed for feedback replaces row 3's label.
- Payloads carry more fields: `scratchpad_dir` on every event, `prompt_id` on every event after SessionStart, and `effort`, `model` and `context_window` on tool events, Stop and SubagentStop.
- After a turn, Claude prefills the input box with a suggested next prompt (`screens/claude-idle-suggestion.txt`) and fires a `SubagentStop` for it with an empty `agent_type` and no SubagentStart. devbox ignores that stop, and sets `CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION=false` for sessions it spawns. The suggestion looks like typed text on screen, so `idle_box` reads that screen as not empty.
- A tool call that ran shows as "Ran 1 shell command" in the scrollback, not as `● Bash(…)`.
- The session transcript has entries of types `api-request` and `data-flow-records` between the messages.

Other observations:
- A Notification `permission_prompt` follows the PermissionRequest a few seconds later. It doesn't come at all when the dialog is answered within about three seconds.
- The "always allow" row's label depends on the rule: "Yes, and always allow access to DIR from this project" or "Yes, and don't ask again for: python3 *". Templates match it by prefix.
- File tools ask "Do you want to create NAME?" (`screens/claude-permission-write.txt`), not "Do you want to proceed?".
- The folder-trust dialog (`screens/claude-trust.txt`) fires no hook. Its cursor starts on "No, exit", and its rows have no digits.
- A fresh idle agent shows an empty input box between two rules, with a placeholder: `❯ Try "…"`. Idle input is typed only when that box is on screen and no dialog is.
- Text plus Enter typed while a dialog is open goes to the dialog, and Enter confirms the highlighted row. This is why delivery checks the screen before every step.
- `transcript-question.jsonl` is an excerpt of the session transcript, from the user's message to the AskUserQuestion call. The agent's text before a prompt is a separate `assistant` entry with a `text` block.

Not re-recorded, carried over unchanged from 2.1.289 (so these screens show the old wording): `claude-permission-auto-mode`, `claude-permission-mode-only`, `claude-plan-auto-mode`, `claude-question-preview`, and the hand-wrapped `claude-permission-narrow`, `claude-permission-narrow-label` and `claude-plan-narrow` (50 columns, not recorded from a live session). They need a session that offers those dialogs; `tests/unit/agents/test_prompts.py` still checks each against its signature.

### Narrow and short terminals

Recorded from the real 2.1.358 terminal UI in Zellij 0.41.2, against a local mock of the Messages API that returned
the tool calls. The size is in the name, as columns x rows. Trailing spaces were cut, and local paths became `/home/user/...`
(in `claude-permission-48x40.txt` the "always allow" row was wrapped again for the shorter path).

- `screens/`: `claude-permission-48x40`, `claude-plan-48x40`, `claude-plan-48x22`, `claude-trust-48x40` and `claude-question-odd-48x30`.
- `walks/`: whole answers as devbox typed them. `=== KEY` starts the screen shown after that key, and `=== START` the first one. `questions.json` holds the questions asked.
- `walks/short-*`: the same in Zellij 0.46.2, with options hidden. The name says what was asked, what was picked and the size. `-from-text-row` starts with the cursor on the free-text row, `-ticked` with option 2 already ticked. `short-questions.json` holds the questions.

What they show:
- A question that takes more than one line has `│ ` before each line, also before an empty one. A one-line question has none.
- A narrow pane breaks a long path in the middle of a word, wraps the tab strip, and wraps a review answer in the column it started in.
- A dialog taller than the pane loses its top, with "↑ N more lines" above the key hints. Page Up scrolls it. "Waiting for your answer (ctrl+end) ↓" then covers part of the last line, and the user's last prompt can cover the first. Ctrl+End scrolls back.
- A question that still doesn't fit hides options. It says so with "↓ 4 more" lines, with an arrow in the cursor's column ("↓ 2. …"), or with "+3 more options" above the key hints. A permission or plan dialog hides its choices without saying so.
- Down and Up move the cursor by one option, bring its row into view and toggle nothing. In a question they stop at the ends. In the plan dialog Up goes from the first choice to the last, and the first Up after a Down on the last choice does nothing.
- A digit works for a hidden option too. On the "Type something" row a digit goes in as text.
- A multi-select that is the only question has no review screen at any height. Tab goes to its "Submit" row and Enter sends.

## Claude Code 2.1.358 on a provider (`claude-2.1.358-provider/`): verified

One turn of a real 2.1.358 session pointed at the mock provider, recorded by `tests/smoke/provider_smoke.py`. It
holds the hook payloads, the provider's request log, the user-config keys before and after, and two screens. Its
[README](claude-2.1.358-provider/README.md) says how it was recorded and what it shows.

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
