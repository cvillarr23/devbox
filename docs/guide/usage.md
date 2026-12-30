# Session usage

For each session with a Claude, Codex or Pi agent, devbox shows what the next reply will cost to resume. A session with several agents shows Claude's. The points below describe Claude; [Codex sessions](#codex-sessions) and [Pi sessions](#pi-sessions) say where they differ.

- **Context** is the input, cache-read and cache-creation tokens of the latest assistant turn: what the next reply re-sends.
- **Cache warmth** compares the time since that turn with the cache lifetime the transcript recorded. Under half of it is *warm*, under all of it *cooling*, past it *cold*. A cold cache is re-read at full price, so a large cold session is the one to hand off (`devbox-handoff`) and `/clear` rather than continue. The lifetime is 1 hour when the turn wrote `ephemeral_1h_input_tokens`, 5 minutes when it wrote `ephemeral_5m_input_tokens`. When the transcript records neither, only the age shows.
- **Totals** are input, output, cache-read and cache-write tokens over the whole transcript. A turn that Claude Code wrote several times (one line per content block) is counted once.
- **Cost** is an *estimate*: the totals priced at a small table of API list prices per model (`PRICES` in `app/devbox/usage.py`, with its source and date; cache writes are 1.25x input for 5m and 2x for 1h). It ignores plan discounts and price changes, and is empty for a model the table doesn't know. Haiku 5.5 costs more for a request whose prompt is over 100,000 tokens, cached tokens included, so each request is priced by its own length. A helper older than this split sends none, and its Haiku 5.5 requests all get the short-prompt price. Update the table when prices change.

Where it shows: the **Usage** widget on the session page, and a context size plus warmth chip on each row of the PM workspace rail. The chip is recomputed from the last turn's time whenever the row redraws. A session card shows the context and window of a Codex session ("Codex · 92k / 258k"), and of a session on a [model provider](../reference/providers.md). A Pi card shows its context and recorded cost ("92k · $0.41").

## Codex sessions

devbox reads the `token_count` events of the thread's rollout file: the `transcript_path` the agent's hook reported, else `sessions/*/*/*/rollout-*-<thread id>.jsonl` under `CODEX_HOME` (`~/.codex` when unset).

- **Context** is the input tokens of the last request, cached ones included. Right after a compaction it is Codex's estimate of what it kept.
- **Window** is the one Codex reports, and the percent is measured against it. The `sessions.context_window` setting applies only to Claude. The warning and high levels apply to both.
- **Totals** are Codex's running totals: input without the cached part, output, cache read, and on a provider that reports them, cache writes.
- **Cost** shows only on a [model provider](../reference/providers.md) that bills per token, from the provider's prices. On a provider the window is the model list's.
- **Cache warmth** is unknown, because Codex records no cache lifetime. Only the age of the last turn shows.

## Pi sessions

devbox reads Pi's JSONL session file: the `transcript_path` the managed extension reported, else `*<session id>*.jsonl` under `PI_CODING_AGENT_SESSION_DIR`, or `sessions/` in `PI_CODING_AGENT_DIR` (`~/.pi/agent` when unset).

- **Context** is the input, cache-read and cache-write tokens of the last assistant message. Pi records no context window, so the chip shows tokens without a window; the context warning and high levels still apply.
- **Totals** are input, output, cache read and cache write tokens over the whole session. Pi's cache write is split into 5-minute and 1-hour writes when it records `cacheWrite1h`.
- **Cost** is Pi's own per-turn recorded cost, shown as **Cost** rather than an estimate. A turn without a recorded cost falls back to the Claude list price for that model; a model with neither shows no cost.
- **Cache warmth** is unknown, because Pi records no cache lifetime. Only the age of the last turn shows.
- **Model ids** are `provider/model`, as Pi records them. A provider that does not record usage adds nothing, so a Pi session with no usage entries stays empty.

## How it is read

The helper reads the agent's transcript, `~/.claude/projects/<cwd-slug>/<session-id>.jsonl` (or the `transcript_path` the agent's hook reported) where the session runs, so remote sessions work through the helper's status snapshot. For Codex and Pi it uses the transcript path or session directory those harnesses record. It remembers the file offset and totals per transcript and parses only the bytes added since the last call; a line still being written is left for the next one, and a shrunk or replaced file is read again from the start. Nothing is bundled from ccusage.

The `usage` helper feature announces this. A gateway shows no usage for a helper without it, and an older gateway ignores the extra snapshot key.

## `devbox stats`: usage, cost and reliability over days

`devbox stats` prints this install's numbers for the last 7 UTC days, today included. `--since DAYS` picks another span, from 1 to 400 days, and `--json` prints the raw report. `--install NAME` shows an install that pushes to this gateway, and `--install all` sums every install and this one (see [collecting other installs' numbers](#collecting-other-installs-numbers)). The numbers come from `GET /api/stats?since=DAYS&install=NAME`. The dashboard's **Stats** page (`/stats`, the chart icon in every page's top bar) shows the same numbers for 7, 30 or 90 days, with an install selector, panels for cost by model, model family and effort, skills, latency by environment, reliability by devbox version and feature use, and the current day marked as still open. Everything is computed from data devbox already keeps on this machine, and nothing is sent to a collector or a third party, so there is no consent to give.

In a session in the two-pod layout or on a remote target, `devbox stats` asks the gateway through the session's helper, so those sessions read the same numbers, private skill names, model ids and other installs' rows included. A `--json` report over about 500 KB is too large to send that way: use a shorter `--since`. `devbox stats installs`, `add-install`, `revoke` and `forget`, and every `devbox telemetry` command, run only on the machine that hosts the gateway.

What it counts:

- **Sessions** that ended in the span, by role (`pm` for a session that had children, else `worker`), agent and environment type, with the median and 90th percentile lifetime, and the **PRs merged** (a `pr` event reaching `merged` in a session's own log, each PR once).
- **Cost and tokens** per day and per [model family](#model-families), PM vs worker, and the cost per merged PR. These are the same list-price estimates as above, except Pi's recorded per-turn cost. A day's spend is what the agents spent on that UTC day, whatever day their session ended.
- **Reliability**, per 100 ended sessions: stop failures, stuck and stalled children (when they open, not when they clear), CI given up on, failed or refused user actions, tool failures, refused tool calls, compactions and children past `context_high`. It also shows how long the status hub's once-a-second tick takes (p50 and p95) and how many ticks failed.
- **What failed**, as counts:
  - Stop failures by API error type, as the `StopFailure` hook names it (`rate_limit`, `authentication_failed`, `server_error` and so on), else `other`.
  - Tool failures by tool: built-in tools by their lowercased name, MCP tools as `mcp_devbox` or `mcp_other`, anything else as `other`.
  - Tool failures by cause: `exit_nonzero` (a shell command's exit code), `timeout`, `denied` (the operating system or a server refused), `not_found`, `invalid_input`, else `other`. A cause is named only when the hook's error text makes it certain. Claude Code fires no failure hook for a permission refusal or for input it rejects before running the tool, so neither counts as a tool failure; auto mode's refusals are counted apart, below. Codex has no failure hooks.
  - Tool calls auto mode refused, by tool, on the same list. They are not tool failures. Claude Code reports only auto mode's refusals (its `PermissionDenied` hook): a `deny` rule, a `PreToolUse` hook's block and choosing No at a prompt are not counted. Codex reports none, and neither does an older remote helper.
  - devbox's own uncaught exceptions, by source and built-in type.
  - No error text, command, path or custom tool name is kept. Failures counted before the breakdown existed, or reported by an older remote helper, are `other`, so each breakdown adds up to its total.

Where the numbers come from:

- The status hub keeps a small sidecar in each session's folder, `stats.json`. It holds the tokens and cost the session's agent spent and the tool failures, refusals and subagents its hooks counted, split by UTC day. Hook signals are dropped when an agent ends, so the sidecar is what keeps them, and it moves into the archive with the session folder. It works the same for remote sessions, from the usage and signals in the helper's status snapshot.
- `launch.json`, in the gateway's folder of each spawned session, holds the agent, model and effort it was launched with. A remote session's own records are only on its target.
- `history.jsonl` provides ended sessions. Each session's event log provides reliability events and merged PRs: only an event's type, time, action, result, PR ref and API error type are read, never its text.
- A session that ended before sidecars existed has its last transcript read once instead, and its whole total counts on the day it ended. It has no tool-failure count. A session already running when sidecars arrived counts its spend so far on the day it is first seen.
- Status-tick timings are kept in memory and written to `<state>/stats/perf.json` every 5 minutes and at shutdown.

The rollup is `<state>/stats/daily.jsonl`, with one row per UTC day. A closed day is computed once and kept, with the prices and families of that time; today is computed again on every read. Rows hold only counts, durations, tokens, costs, enum fields (role, agent, model family, environment type, event kind) and the names of the skills used. They have no session names, titles, URLs, paths or other text. A private skill's name and a model id are never pushed or exported ([skill names](telemetry.md#skill-names)), but sessions this gateway runs can read them with `devbox stats`, on remote targets too. A model without a known price shows `unknown` instead of a cost, and one that isn't billed per token shows none. The files are `0600` in a `0700` folder. Each row is a list of `counters` and `histograms` keyed by a name and its fields (for example `agent.cost_usd {family, role}` or `perf.status_tick_seconds`), so the planned telemetry collector can reuse them. Percentiles are read from fixed histogram buckets, interpolated inside the bucket.

### Model families

A session counts under the family it spent the most tokens with. Before it has spent any, it counts under the model it was launched with.

| Family | Models |
|---|---|
| `opus-5-6`, `sonnet-5-5`, `haiku-5-5` and so on | A version in the price table. `opus-4` is Opus 4.5 to 4.8, and `sonnet-4` is Sonnet 4, 4.5 and 4.6. |
| `opus`, `sonnet`, `haiku`, `fable`, `mythos` | A session launched with an alias that has not reported its real model, or a version the price table doesn't list. Neither has a cost. |
| `claude` | A Claude Code session whose model isn't known. |
| `other` | A model that is not Claude, including Pi models from other providers. |

A session no agent ran in has the agent `unknown` and no family or effort. Effort `default` means the session was launched without one, or the gateway has no record of its launch: a remote session that devbox did not spawn, or one from before the gateway kept `launch.json`.

Closed days from before these families keep the old ones: there, `opus` is Opus 5.6, 5 and 4.x, `sonnet-5` is every Sonnet 5.x, `fable-5` is every Fable 5.x, and an alias or a session with no agent can be `other`.

### Collecting other installs' numbers

A gateway can also be a **collector**: other gateways you run push their daily rows to it, and it keeps them per install. This is the private push described in [Telemetry](telemetry.md). Collecting is off until you turn it on.

In the dashboard, **Settings → Privacy & security → Telemetry → Collector** has it all in one place:
- the **Collect from other installs** switch;
- the installs, each with its version, deploy type, OS and last push, and Revoke and Forget buttons that ask first;
- **Add an install**, which shows the new push token once;
- **Pause senders** for 24 hours or 7 days, or resume them;
- the lowest catalog schema accepted;
- **Export for Grafana**: create the export token, shown once, or revoke it.

The same thing works from the collector's machine, in your own terminal:

- `devbox stats installs` lists the installs it knows: name, version, deploy type, OS, whether it has a token, and the last push.
- `devbox stats add-install NAME` adds an install and prints its push token, **shown only this once**. Names are 1-32 lowercase letters, digits and dashes. `this` (the collector's own rows) and `all` are reserved.
- `devbox stats revoke NAME` deletes the token, so the install's next push gets 401. Its rows stay.
- `devbox stats forget NAME [--keep-token]` deletes the install's rows and, unless `--keep-token`, its token too.

The three commands that change installs are refused inside a session, and the dashboard routes behind them are user actions, so an agent can't pair an install. `<state>/stats/installs.json` (`0600`) keeps only each token's SHA-256. Rows are in `<state>/stats/installs/NAME/daily.jsonl` (`0600`), one per day. A later push for the same day replaces the earlier row. Rows older than 730 days are pruned when the install pushes, and once a day.

`GET /api/stats?install=NAME` reads one install's rows, and `install=all` sums every install with this one. The default is `this`. The Stats page's install selector arrives later.

`POST /api/stats/push` takes a push token (`Authorization: Bearer dbxp_…`) and works with no other credential. The install comes from the token, never from the body. Every other route refuses a push token. Behind Cloudflare Access, the senders also need an Access service token. The gateway accepts a service token's JWT (it has no email) only on `POST /api/stats/push` and [`GET /api/stats/export`](#reading-the-numbers-from-grafana) and refuses it on every other route, even with `DEVBOX_ACCESS_EMAILS` unset. Limit that token to this path in Access too: see [Cloudflare Access](../install/cloudflare-access.md). The route answers:

| Code | When |
|---|---|
| 200 `{accepted, rejected, min_schema, pause_until?}` | Rows were checked one by one against [the catalog](telemetry.md#the-catalog). A row is rejected with a reason when it doesn't match, or when its day is in the future or more than 14 days old |
| 400 | The body isn't a push: exactly `schema`, `install` and `rows` |
| 401 | The token is missing, unknown or revoked |
| 413 | Over 64 KiB on the wire, over 512 KiB decoded, over 14 rows, or over 2000 counters and histograms |
| 429 with `Retry-After` | More than 12 pushes from the install in an hour |
| 503 with `Retry-After` | Collecting is off |

`PATCH /api/stats/collector` also sets `pause_until`, a UTC time like `2026-12-31T00:00:00Z` before which senders don't push, and `min_schema`, the lowest catalog schema the collector accepts.

### Reading the numbers from Grafana

`GET /api/stats/export?since=DAYS&install=NAME` returns the rows as a flat JSON array, for Grafana's [Infinity datasource](https://grafana.com/grafana/plugins/yesoreyeram-infinity-datasource/). `since` is 1-400 days, today included (default 30). `install` is a name, `this`, or `all` (the default), which returns each install's records side by side and sums nothing.

```json
[{"day": "2026-12-24", "install": "laptop", "devbox_version": "0.33.0", "name": "agent.tokens",
  "family": "opus-5-5", "role": "worker", "kind": "input", "value": 1200},
 {"day": "2026-12-24", "install": "laptop", "devbox_version": "0.33.0", "name": "perf.spawn_seconds",
  "env_type": "local", "le": 5, "value": 3}]
```

A record is one value: `day`, `install`, `devbox_version`, `name`, the event's [fields](telemetry.md#the-catalog) and `value`. A histogram gives one record per non-empty bucket, where `le` is the bucket's upper edge (`null` for the last, unbounded one) and `value` its count.

The route takes only an **export token** (`Authorization: Bearer dbxe_…`), in every auth mode. Create it in **Settings → Privacy & security → Telemetry → Collector → Export for Grafana**. It is shown once, only its SHA-256 is kept, and there is one at a time. It reads these records and nothing else: every other route refuses it, and the export refuses a push token. Creating and revoking it are user actions.

| Code | When |
|---|---|
| 200 | The records |
| 400 | `since` is not from 1 to 400 |
| 401 | The token is missing, unknown or revoked |
| 404 | No install by that name |
| 413 | Over 50,000 records: use a smaller `since` or one install |

Behind Cloudflare Access, Grafana also needs an Access service token of its own, limited to this path: see [Cloudflare Access](../install/cloudflare-access.md). A provisioned datasource, with every secret taken from the environment your deployment's secret store fills (never write them into the repo):

```yaml
apiVersion: 1
datasources:
  - name: devbox
    type: yesoreyeram-infinity-datasource
    jsonData:
      auth_method: bearerToken
      allowedHosts:
        - https://devbox.example.com
      httpHeaderName1: CF-Access-Client-Id
      httpHeaderName2: CF-Access-Client-Secret
    secureJsonData:
      bearerToken: $DEVBOX_EXPORT_TOKEN
      httpHeaderValue1: $CF_ACCESS_CLIENT_ID
      httpHeaderValue2: $CF_ACCESS_CLIENT_SECRET
```

Leave the two headers out when the collector isn't behind Access. In a panel, query type JSON from the URL `https://devbox.example.com/api/stats/export?since=30` with the backend parser, then make `day` a time column and `value` a number column. Filter on `name` to pick the event to chart.

### Pairing an install

To send an install's rows to your collector, pair it with the push token from `devbox stats add-install NAME` on the collector. In the dashboard, **Settings → Privacy & security → Telemetry → Pairing** lists what is sent and what is never sent, and has the URL and token fields and **Pair and start sending**. Once paired it shows the collector's host, the last and next push, and **Unpair**. From your own terminal (refused inside a session):

```sh
devbox telemetry pair https://devbox.example.com --token-file ~/push-token.txt
# behind Cloudflare Access, add the service token too:
devbox telemetry pair https://devbox.example.com --token-file ~/push-token.txt \
  --access-id ID.access --access-secret-file ~/access-secret.txt
devbox telemetry status
devbox telemetry unpair
```

The URL is the collector gateway's address only, and must be `https://` (plain `http://` only to `127.0.0.1` with `DEVBOX_TELEMETRY_DEV=1`, for testing). The tokens are kept in `<state>/stats/push-token` (`0600`), never in `config.toml`, session env or logs. Pairing turns the Send switch on. Unpairing deletes the tokens and stops sending; the days the collector already accepted stay recorded, so pairing again with it doesn't resend them. Pairing and unpairing are user actions, so an agent can't pair an install. The gateway logs each pair and unpair with the collector's host.
