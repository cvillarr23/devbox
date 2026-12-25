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

## `devbox stats`: usage, cost and reliability over days

`devbox stats` prints this install's numbers for the last 7 UTC days, today included. `--since DAYS` picks another span, from 1 to 400 days, and `--json` prints the raw report. The numbers come from `GET /api/stats?since=DAYS`. The dashboard's **Stats** page (`/stats`, the chart icon in every page's top bar) shows the same numbers for 7, 30 or 90 days. Everything is computed from data devbox already keeps on this machine, and nothing is sent anywhere: there is no consent to give and no network involved.

What it counts:

- **Sessions** that ended in the span, by role (`pm` for a session that had children, else `worker`), agent and environment type, with the median and 90th percentile lifetime, and the **PRs merged** (a `pr` event reaching `merged` in a session's own log, each PR once).
- **Cost and tokens** per day and per model family (the price-table entry a model matches, such as `opus-5-5`, `sonnet-4` or `haiku-4-5`, else `other`), PM vs worker, and the cost per merged PR. These are the same list-price estimates as above. A day's spend is what the agents spent on that UTC day, whatever day their session ended.
- **Reliability**, per 100 ended sessions: stop failures, stuck and stalled children (when they open, not when they clear), CI given up on, failed or refused user actions, tool failures, compactions and children past `context_high`. It also shows how long the status hub's once-a-second tick takes (p50 and p95) and how many ticks failed.

Where the numbers come from:

- The status hub keeps a small sidecar in each session's folder, `stats.json`. It holds the tokens and cost the session's agent spent and the tool failures and subagents its hooks counted, split by UTC day. Hook signals are dropped when an agent ends, so the sidecar is what keeps them, and it moves into the archive with the session folder. It works the same for remote sessions, from the usage and signals in the helper's status snapshot.
- `history.jsonl` provides ended sessions. Each session's event log provides reliability events and merged PRs: only an event's type, time, action, result and PR ref are read, never its text.
- A session that ended before sidecars existed has its last transcript read once instead, and its whole total counts on the day it ended. It has no tool-failure count. A session already running when sidecars arrived counts its spend so far on the day it is first seen.
- Status-tick timings are kept in memory and written to `<state>/stats/perf.json` every 5 minutes and at shutdown.

The rollup is `<state>/stats/daily.jsonl`, with one row per UTC day. A closed day is computed once and kept; today is computed again on every read. Rows hold only counts, durations, tokens, costs and enum fields (role, agent, model family, environment type, event kind). They have no session names, titles, URLs, paths or text. The files are `0600` in a `0700` folder. Each row is a list of `counters` and `histograms` keyed by a name and its fields (for example `agent.cost_usd {family, role}` or `perf.status_tick_seconds`), so the planned telemetry collector can reuse them. Percentiles are read from fixed histogram buckets, interpolated inside the bucket.
