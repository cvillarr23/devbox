# Codex CLI 0.180 rollout (`rollout.jsonl`)

Recorded from the real 0.180.0 binary, run with `codex exec` in a throwaway `CODEX_HOME` with no login, against a
local mock Responses server that reported made-up token counts. `model_auto_compact_token_limit` was 4000.

Three runs of one thread: the first turn (two requests), `exec resume --last`, and `exec resume --last -m gpt-5.4`,
which compacted before its turn.

Trimmed: only `session_meta`, `turn_context`, `compacted` and the `token_count`, `task_started` and `task_complete`
events are kept, without instructions or message text. Paths became `/home/user/...`. Token counts are unchanged.
