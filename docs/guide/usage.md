# Session usage

For each session with a Claude agent, devbox shows what the next reply will cost to resume. Codex sessions show nothing.

- **Context** is the input, cache-read and cache-creation tokens of the latest assistant turn: what the next reply re-sends.
- **Cache warmth** compares the time since that turn with the cache lifetime the transcript recorded. Under half of it is *warm*, under all of it *cooling*, past it *cold*. A cold cache is re-read at full price, so a large cold session is the one to hand off (`devbox-handoff`) and `/clear` rather than continue. The lifetime is 1 hour when the turn wrote `ephemeral_1h_input_tokens`, 5 minutes when it wrote `ephemeral_5m_input_tokens`. When the transcript records neither, only the age shows.
- **Totals** are input, output, cache-read and cache-write tokens over the whole transcript. A turn that Claude Code wrote several times (one line per content block) is counted once.
- **Cost** is an *estimate*: the totals priced at a small table of API list prices per model (`PRICES` in `app/devbox/agents/usage.py`, with its source and date; cache writes are 1.25x input for 5m and 2x for 1h). It ignores plan discounts and price changes, and is empty for a model the table doesn't know. Update the table when prices change.

Where it shows: the **Usage** widget on the session page, and a context size plus warmth chip on each row of the PM workspace rail. The chip is recomputed from the last turn's time whenever the row redraws.

## How it is read

The helper reads the agent's transcript, `~/.claude/projects/<cwd-slug>/<session-id>.jsonl` (or the `transcript_path` the agent's hook reported) where the session runs, so remote sessions work through the helper's status snapshot. It remembers the file offset and totals per transcript and parses only the bytes added since the last call; a line still being written is left for the next one, and a shrunk or replaced file is read again from the start. Nothing is bundled from ccusage.

The `usage` helper feature announces this. A gateway shows no usage for a helper without it, and an older gateway ignores the extra snapshot key.
