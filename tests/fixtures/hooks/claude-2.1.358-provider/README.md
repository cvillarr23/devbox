# Claude Code 2.1.358 on a provider

One turn of a real Claude Code 2.1.358 session pointed at a model provider: the mock in
[`tests/fixtures/provider/mock_anthropic.py`](../../provider/mock_anthropic.py). The recording was made with
`python3 tests/smoke/provider_smoke.py --claude <2.1.358 binary> --record <dir>`.

The session got its environment from devbox's own `spawn.provider_env` and `spawn.provider_window`:
- `ANTHROPIC_BASE_URL` set to the mock
- the key in `ANTHROPIC_AUTH_TOKEN`, with `ANTHROPIC_API_KEY` empty
- model `mock-org/large-1`, small model `mock-small:1b`

It ran with `--permission-mode default` in a 140x50 terminal rendered by pyte, with a throwaway HOME,
CLAUDE_CONFIG_DIR and devbox state dir. The config dir started with a stored claude.ai login and onboarding done.
Every event ran this branch's `devbox-status hook` through a wrapper that saved the payload first.

The flow:
1. The prompt contains `MOCK_TOOL`, so the mock answers with a Bash `touch mock-tool-ran`. Claude Code asks
   permission.
2. While the dialog is open, an urgent devbox message (`MOCK_MESSAGE …`) is queued, and `1` approves.
3. The turn ends. The first Stop blocks with the message, the model answers again, and the second Stop
   (`stop_hook_active`) ends the turn.

| File | What it holds |
|---|---|
| `payloads.jsonl` | Every hook payload, in order: SessionStart, UserPromptSubmit, PreToolUse, PermissionRequest, PostToolUse, Stop, Stop. Local paths became `/home/user/...`, and nothing else was changed. |
| `requests.jsonl` | The mock's request log: path, model, the auth header names (never values), stream, tool count, and which markers the request text contains. |
| `config.json` | The top-level keys of the config dir's `.claude.json` before and after. |
| `transcript-models.json` | The `model` of every assistant entry in the session transcript. |
| `screens/` | The terminal at the permission dialog and after the turn. Runs of blank lines were cut to one. |

What the recording shows:
- **No API-key dialog.** No `customApiKeyResponses` is written, and `.credentials.json` is unchanged.
- **Auth.** Every request carries a bearer token and no `x-api-key`.
- **Models.** Requests name only the provider's models. The small model gets the two requests without tools (the
  session title, and a background request after the turn).
- **Model fields.** The transcript, the hook payloads' `model` and the banner name `mock-org/large-1`.
- **Context window.** Claude Code doesn't know the model, so tool events report a 1M context window
  (`context_window.context_window_size`). That is why devbox sets `CLAUDE_CODE_AUTO_COMPACT_WINDOW` from the
  provider's `context`.
- **Prompts and channels behave as on the plan.** The PermissionRequest makes the prompt card, and the Stop
  hook delivers the queued message. The request that follows the block contains it.
