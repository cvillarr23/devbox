# Telemetry

Telemetry lets the maintainer see how their own devbox installs are used, side by side: which skills, models and effort sessions use, what a PM costs compared with its workers, the cost per merged PR, the error rate per devbox version, latency, and which features get used. The design is in [the telemetry ADR](../design/telemetry.md) and [its threat model](../design/telemetry-threat-model.md).

## What is sent, and when

Each gateway keeps its own daily rollup for [`devbox stats`](usage.md#devbox-stats-usage-cost-and-reliability-over-days), and that needs no consent because nothing is sent. Sessions this gateway runs can read it with `devbox stats`, private skill names and model ids included. That covers sessions on remote targets and in a workers pod, where the answer goes to that machine through the session's helper.

Sending is off by default. A gateway sends only after you pair it with a collector gateway you run (see [pairing an install](usage.md#pairing-an-install)). Pairing is the consent. Then it pushes its daily rollup rows to that collector, and only fields declared in the catalog below can be in them.

The gateway pushes every `telemetry.push_every` (1 hour, or 24 hours), at a minute picked at random once per start, and right after you pair from the dashboard. Each push is the body `devbox telemetry show` prints: the closed days the collector hasn't accepted yet, then today's open row, at most 14 rows. A row the catalog or the scrubber refuses is left out and counted once as `telemetry.dropped{reason=push_invalid}`; the other rows still go. The push goes over HTTPS to the paired host only, through `HTTPS_PROXY` when it is set, verified against `SSL_CERT_FILE` (the CA bundle `bin/devbox-net-env` builds), and follows no redirect. What the gateway does with each answer:

| Answer | What the sender does |
|---|---|
| 200 | Marks the accepted days sent and counts the rejected ones as `push_rejected`. Keeps `pause_until` and `min_schema`. |
| 400 | Counts `push_invalid` and never sends the same bytes again. |
| 401 | Stops: the collector revoked the token. Status shows "unpaired by the collector"; pair again to keep sending. |
| 413 | Halves the rows per push until one is accepted. |
| 429, 503, any other code, a redirect, or no answer | Waits 1 h, 2 h, 4 h … up to 24 h (±10%), or as long as `Retry-After` says. |
| `min_schema` above this devbox's catalog | Stops until devbox is updated. |

Closed days the collector would no longer take (over 14 days old) and that were never sent are counted once as `telemetry.dropped{reason=too_old}`.

## Turning it on and off

The first match wins:

1. `DO_NOT_TRACK=1`: off.
2. `DEVBOX_TELEMETRY=0|off|false` or `1|on|true`.
3. `[telemetry] enabled` in `config.toml` when `[telemetry] locked = true`, for managed machines. The dashboard and CLI can't change it.
4. The Send switch: **Settings → Privacy & security → Telemetry**, or `devbox telemetry on|off` in your own terminal (refused inside a session). An install that isn't paired is off (`source: unpaired`), whatever the switch says, and pairing turns the switch on.
5. Otherwise off.

Unpairing, or any of the above turning telemetry off, stops sending at once.

## Never sent

- No content: no prompt text, answers, code, file paths, repo or branch names, session names, hostnames, usernames, emails, tokens or URLs.
- No content sampling, ever.
- No third-party analytics SDKs or services.
- Nothing from inside sessions: hooks, the MCP server, the CLI and remote helpers never open a network connection for telemetry. Only the gateway sends.

### Skill names

Skills bundled with devbox, built into Claude Code or from a public plugin are sent by name. Any other skill, such as your own or one from a private plugin, is sent as `other`, summed into one count.

This install's own [`devbox stats`](usage.md#devbox-stats-usage-cost-and-reliability-over-days) and Stats page show every skill's real name, because those numbers stay on the machine. The name becomes `other` when a push, **View next push** or the download is built.

- The Grafana export also says `other` for this install. **Settings → Privacy & security → Telemetry** can allow real names there (`telemetry.export_skill_names`, off by default).
- A day keeps up to 50 counts of private skills, one per skill, model family and role. Later ones count as `other`. A name over 100 characters, or one with anything but letters, digits, `.`, `-`, `_` and `:`, counts as `other` too.
- Uses counted as `other` before devbox kept names can't be recovered.
- Update a collector before its senders: an older one rejects every day that names a skill it doesn't know.

### Model names

A model id can name a private deployment, so none is ever sent. This install's own `devbox stats` and Stats page list each model of a model provider, and every other model that isn't Claude, by its id, also to `devbox stats` in a session on a remote target. A push, **View next push**, the download and the Grafana export count them as `other`, or as the Claude family when the id names one.

For a provider session, the cost that is sent is the provider's price for the model, not Claude's list price. For a Pi session it is Pi's recorded per-turn cost when Pi records one, else the list-price fallback. The provider kind is one of a closed set (`openrouter`, `claude_bridge`, `anthropic`, `openai`, `other`, `unknown`), derived from the configured provider, never a raw provider id or URL.

## Agent fields

- **`error.tool_refusal`** counts the calls Claude Code's auto mode refused, by tool. They are in no failure counter. It holds tool names from the fixed list only, never the call or the reason. Update the collector before its senders.
- **`error.stop_failure`** and **`error.tool_failure`** split `error.event{kind=stop_failure}` and `agent.tool_failures` by API error type, and by tool and cause. They hold names from fixed lists only, never error text. Update the collector before its senders: an older one rejects every day that holds them, and the sender tries a rejected day again for 14 days.
- **`agent.session`** is counted once, on the day a session ended.
  - `family` is the model family the session spent the most tokens with. With no spend, it is the family of the model the session was launched with (the model the hooks recorded, else `launch.json` or `spawn.json`). [Model families](usage.md#model-families) lists the values. A session no agent ran in is sent without `family` and `effort`.
  - `effort` is the effort it was launched with, or `default` when none was named. Pi may report `off`.
  - `provider` is the closed provider kind above, when known.
- **`agent.skill`** is counted each time Claude calls its Skill tool (the `PreToolUse` hook).
  - The hook leaves only the skill's name in the session's spool. The gateway keeps it in this install's rollup, and names a private skill `other` in anything that is sent ([skill names](#skill-names)).
  - A bundled skill counts by its plain name, also when Claude names it through the devbox plugin (`devbox:devbox-msg` is `devbox-msg`).
  - A public plugin's skill counts as `plugin.skill`. A private plugin's is kept the same way and sent as `other`.
  - The gateway adds `role` (`pm` when another session is its child) and `family` (the model of the session's last turn, else its launch model).
- **Turns.** When a session ends, it adds one count to each of `agent.prompts`, `agent.answers`, `agent.idle_seconds` and `agent.waiting_seconds`, in the bucket of its totals over its whole life.
  - Prompts are `UserPromptSubmit` events. Answers are `Stop` events; a `Stop` that follows a stop hook's block is the same answer.
  - Idle time runs from a `Stop` to the next prompt.
  - Waiting time runs from a `PermissionRequest` to the `PostToolUse`, `PostToolUseFailure`, prompt or `Stop` that ends it.
  - One stretch counts for at most a day. The counts come from the hooks (`turns` in the pane's signals) and are kept per day in the session's `stats.json`.
  - A session whose hooks were older than these counts adds nothing, rather than counting as never prompted.
- **`agent.mcp`** is counted on each `PreToolUse` of an MCP tool. The server is `devbox` for devbox's own server (`mcp__devbox__…`, or `mcp__plugin_devbox_devbox__…` through the plugin) and `other` for any other server. The hook writes only that, never the server's name. It shows how much agents lean on devbox's server against others; `mcp.tool` counts devbox's own calls by tool and result, at the gateway.
- **Codex** sessions get `agent.session` with family and effort, and the turn counts: Codex 0.180 fires `UserPromptSubmit`, `PermissionRequest`, `PostToolUse` and `Stop`.
  - They get no `agent.skill`: Codex has no Skill tool for its hooks to see.
  - Waiting time can end only on a `PostToolUse`, a prompt or a `Stop`, since Codex has no `PostToolUseFailure`.
  - `agent.mcp` counts a Codex MCP call only if Codex reports it to `PreToolUse` as `mcp__<server>__<tool>`. No recorded Codex payload shows one yet.
- **Pi** sessions get `agent.session` with agent `pi`, family, effort and provider kind, plus the turn counts from the managed extension's lifecycle events (prompt, answer, idle, tool failures and compaction).
  - They get no `agent.skill` or `agent.mcp`, and no waiting time: Pi has no skill or MCP hook, and no permission prompt.
  - Cost is Pi's recorded per-turn cost, falling back to the list price for a model that records none; model ids stay local as above.

## The catalog

`app/devbox/store/telemetry_catalog.py` declares every event and field. Nothing outside it can be sent. Every field is one of these types, and there is no free string type:

| Type | Sent as |
|---|---|
| enum | one of the listed values; each matches `[a-z0-9_.-]{1,48}` |
| int | an integer in range |
| number | a number in range, rounded to 6 decimals; for exact daily token and cost sums |
| bucket | histogram counts over fixed edges, never raw samples |
| hash8 | 8 hex characters, such as an error's code location |
| version | `\d+\.\d+\.\d+(-\w+)?` |
| bool | `true` or `false` |

A counter's value is the day's total. Its fields say what it is split by.

<!-- telemetry-catalog:start -->

Schema version: 1.

| Event | v | Kind | Value | Fields | Purpose |
|---|---|---|---|---|---|
| `agent.answers` | 1 | histogram | counts over edges 0, 1, 2, 5, 10, 20, 50, 100, 200 | `role`: pm, worker | Answers the agent finished, per ended session. |
| `agent.compact` | 1 | counter | int from 0 to 1000000000 | `role`: pm, worker | Context compactions. |
| `agent.context_high` | 1 | counter | int from 0 to 1000000000 | none | Times a session's context ran high. |
| `agent.cost_usd` | 3 | counter | number from 0 to 1000000 | `family`: one of 20 values, listed below<br>`role`: pm, worker<br>`provider` (optional): openrouter, claude_bridge, anthropic, openai, other, unknown | Estimated cost in US dollars, by model family, role and provider kind. |
| `agent.idle_seconds` | 1 | histogram | counts over edges 60, 300, 900, 1800, 3600, 7200, 14400, 28800, 86400 | `role`: pm, worker | Seconds finished answers waited for the next prompt, per ended session. |
| `agent.lifetime_seconds` | 1 | histogram | counts over edges 300, 900, 1800, 3600, 7200, 14400, 28800, 86400, 172800, 604800 | `role`: pm, worker | How long sessions lived, from start to end. |
| `agent.mcp` | 1 | counter | int from 0 to 1000000000 | `server`: devbox, other<br>`role`: pm, worker | MCP tool calls, by server: devbox's own, any other as other. |
| `agent.prompts` | 1 | histogram | counts over edges 0, 1, 2, 5, 10, 20, 50, 100, 200 | `role`: pm, worker | Prompts the user sent, per ended session. |
| `agent.session` | 4 | counter | int from 0 to 1000000000 | `role`: pm, worker<br>`agent`: claude, codex, pi, unknown<br>`env_type`: local, ssh, kubernetes, other, unknown<br>`family` (optional): one of 20 values, listed below<br>`effort` (optional): off, minimal, low, medium, high, xhigh, max, default<br>`provider` (optional): openrouter, claude_bridge, anthropic, openai, other, unknown | Sessions that ended, by role, agent, env type, model family, effort and provider kind. |
| `agent.skill` | 3 | counter | int from 0 to 1000000000 | `skill`: one of 60 values, listed below<br>`family`: one of 20 values, listed below<br>`role`: pm, worker | Skill uses: a bundled, built-in or public skill by name, any other skill as other. |
| `agent.subagent_seconds` | 1 | counter | number from 0 to 100000000 | `role`: pm, worker | Seconds subagents ran. |
| `agent.subagents` | 1 | counter | int from 0 to 1000000000 | `role`: pm, worker | Subagents that finished. |
| `agent.tokens` | 3 | counter | number from 0 to 1000000000000 | `family`: one of 20 values, listed below<br>`role`: pm, worker<br>`kind`: input, output, read, write<br>`provider` (optional): openrouter, claude_bridge, anthropic, openai, other, unknown | Tokens spent, by model family, role, provider kind and token kind. |
| `agent.tool_failures` | 1 | counter | int from 0 to 1000000000 | `role`: pm, worker | Tool calls that failed. |
| `agent.waiting_seconds` | 1 | histogram | counts over edges 60, 300, 900, 1800, 3600, 7200, 14400, 28800, 86400 | `role`: pm, worker | Seconds permission requests waited for the user, per ended session. |
| `cli.command` | 2 | counter | int from 0 to 1000000000 | `command`: one of 66 values, listed below<br>`result`: ok, error, refused | devbox CLI commands that reached the gateway, by command and result. |
| `error.crash` | 1 | counter | int from 0 to 1000000000 | `source`: server | Gateway starts that followed a crash of the previous run. |
| `error.event` | 1 | counter | int from 0 to 1000000000 | `kind`: stop_failure, stuck, stalled, ci_gave_up | Reliability events, by kind. |
| `error.exception` | 2 | counter | int from 0 to 1000000000 | `source`: gateway, hub, helper, hook, web<br>`exc_type`: one of 56 values, listed below<br>`frame`: hash8 | Uncaught exceptions, by source, built-in type and code location. |
| `error.status_tick` | 1 | counter | int from 0 to 1000000000 | none | Status-hub ticks that failed. |
| `error.stop_failure` | 1 | counter | int from 0 to 1000000000 | `error`: one of 12 values, listed below | Turns that stopped on an API error, by error type. |
| `error.tool_failure` | 1 | counter | int from 0 to 1000000000 | `tool`: one of 22 values, listed below<br>`cause`: denied, timeout, exit_nonzero, not_found, invalid_input, other | Tool calls that failed, by tool and cause. |
| `error.tool_refusal` | 1 | counter | int from 0 to 1000000000 | `tool`: one of 22 values, listed below | Tool calls auto mode refused, by tool. |
| `error.user_action` | 1 | counter | int from 0 to 1000000000 | `result`: failed, refused | Dashboard actions that failed or were refused. |
| `mcp.tool` | 2 | counter | int from 0 to 1000000000 | `tool`: one of 37 values, listed below<br>`result`: ok, error, refused | MCP tool calls that reached the gateway, by tool and result. |
| `perf.remote_snapshot_age_seconds` | 1 | histogram | counts over edges 1, 2, 5, 10, 30, 60, 120 | `env_type`: local, ssh, kubernetes, other, unknown | Age of the remote helper snapshot at each status tick. |
| `perf.spawn_seconds` | 1 | histogram | counts over edges 0.5, 1, 2, 5, 10, 30, 60, 120 | `env_type`: local, ssh, kubernetes, other, unknown<br>`agent`: claude, codex, pi, unknown | From a spawn request to the agent's first SessionStart. |
| `perf.status_tick_seconds` | 1 | histogram | counts over edges 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5 | none | How long status-hub ticks took. |
| `perf.terminal_switch_seconds` | 1 | histogram | counts over edges 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5 | `env_type`: local, ssh, kubernetes, other, unknown | From a click on a session to its terminal loading. |
| `perf.ws_reconnect` | 1 | counter | int from 0 to 1000000000 | `env_type`: local, ssh, kubernetes, other, unknown<br>`side`: server, tree_stream | Terminal relays that ended without a client close, and tree stream reconnects. |
| `pr.merged` | 1 | counter | int from 0 to 1000000000 | `role`: pm, worker | Pull requests merged, by the role of the session that opened them. |
| `telemetry.dropped` | 2 | counter | int from 0 to 1000000000 | `reason`: one of 16 values, listed below | Events or rows that were not counted or sent, by reason. |
| `ui.feature` | 4 | counter | int from 0 to 1000000000 | `feature`: one of 15 values, listed below | Dashboard features used, counted by the page. |

Install, sent once per push: `devbox_version`: version; `deploy`: docker, kubernetes, native; `platform`: linux, darwin; `arch`: x86_64, arm64; `env_types`: list of local, ssh, kubernetes.

`command`: `todo.add`, `todo.start`, `todo.done`, `todo.block`, `todo.complete`, `todo.list`, `needs.add`, `needs.list`, `needs.done`, `needs.dismiss`, `needs.merge`, `board.show`, `board.order`, `board.dep`, `journal.add`, `journal.import`, `journal.list`, `handoff.write`, `handoff.show`, `widget.list`, `widget.get`, `widget.set`, `widget.patch`, `succeed`, `session.set`, `wait-ci`, `watch.child`, `watch.pr`, `watch.run`, `watch.list`, `watch.cancel`, `attention.dismiss`, `attention.snooze`, `attention.seen`, `attention.unseen`, `attention.workflow`, `merge-ok`, `doctor`, `report`, `stats`, `telemetry.on`, `telemetry.off`, `telemetry.status`, `update`, `dotfiles.status`, `env.list`, `env.bootstrap`, `forward`, `spawn`, `models`, `kill`, `adopt`, `detach`, `events`, `prompts`, `wait`, `msg.send`, `msg.config`, `msg.inbox`, `msg.ack`, `msg.who`, `notes.cat`, `notes.append`, `notes.write`, `open`, `other`.

`error`: `rate_limit`, `authentication_failed`, `oauth_org_not_allowed`, `account_on_hold`, `billing_error`, `invalid_request`, `model_not_found`, `server_error`, `max_output_tokens`, `cloud_credential_error`, `unknown`, `other`.

`exc_type`: `arithmeticerror`, `assertionerror`, `attributeerror`, `baseexception`, `baseexceptiongroup`, `blockingioerror`, `brokenpipeerror`, `buffererror`, `childprocesserror`, `connectionabortederror`, `connectionerror`, `connectionrefusederror`, `connectionreseterror`, `eoferror`, `exception`, `exceptiongroup`, `fileexistserror`, `filenotfounderror`, `floatingpointerror`, `generatorexit`, `importerror`, `indentationerror`, `indexerror`, `interruptederror`, `isadirectoryerror`, `keyboardinterrupt`, `keyerror`, `lookuperror`, `memoryerror`, `modulenotfounderror`, `nameerror`, `notadirectoryerror`, `notimplementederror`, `oserror`, `overflowerror`, `permissionerror`, `processlookuperror`, `recursionerror`, `referenceerror`, `runtimeerror`, `stopasynciteration`, `stopiteration`, `syntaxerror`, `systemerror`, `systemexit`, `taberror`, `timeouterror`, `typeerror`, `unboundlocalerror`, `unicodedecodeerror`, `unicodeencodeerror`, `unicodeerror`, `unicodetranslateerror`, `valueerror`, `zerodivisionerror`, `other`.

`family`: `opus-5-6`, `opus-5-5`, `opus-5`, `opus-4`, `sonnet-5-6`, `sonnet-5-5`, `sonnet-5`, `sonnet-4`, `fable-5-2`, `fable-5-1`, `fable-5`, `haiku-5-5`, `haiku-4-5`, `opus`, `sonnet`, `haiku`, `fable`, `mythos`, `claude`, `other`.

`feature`: `pm_maximize`, `pm_rail`, `prompt_card`, `widget_needs`, `widget_todo`, `widget_activity`, `widget_notes`, `widget_ports`, `widget_files`, `widget_work`, `widget_git`, `widget_settings`, `widget_agents`, `widget_usage`, `other`.

`reason`: `cap`, `unknown_event`, `bad_field`, `late`, `bad_request`, `secret`, `long_run`, `email`, `url`, `ip`, `path`, `hostname`, `identity`, `push_rejected`, `push_invalid`, `too_old`.

`skill`: `devbox-bao-elevate`, `devbox-browser`, `devbox-handoff`, `devbox-journal`, `devbox-msg`, `devbox-needs`, `devbox-notes`, `devbox-spawn`, `devbox-todo`, `devbox-work-manager`, `artifact-capabilities`, `artifact-diagramming`, `batch`, `claude-api`, `claude-approvals`, `claude-in-chrome`, `code-review`, `dataviz`, `debug`, `deep-research`, `design`, `design-sync`, `doctor`, `eval-builder`, `fewer-permission-prompts`, `init`, `keybindings-help`, `loop`, `motion`, `plugin-authoring`, `review`, `run`, `run-skill-generator`, `schedule`, `security-review`, `ship`, `simplify`, `slides`, `steward`, `update-config`, `verify`, `whiteboard`, `workflow-authoring`, `superpowers.brainstorming`, `superpowers.diagnosing-superpowers`, `superpowers.dispatching-parallel-agents`, `superpowers.executing-plans`, `superpowers.finishing-a-development-branch`, `superpowers.receiving-code-review`, `superpowers.requesting-code-review`, `superpowers.subagent-driven-development`, `superpowers.systematic-debugging`, `superpowers.test-driven-development`, `superpowers.using-git-worktrees`, `superpowers.using-superpowers`, `superpowers.verification-before-completion`, `superpowers.writing-plans`, `superpowers.writing-skills`, `frontend-design.frontend-design`, `other`.

`tool`: `notes_read`, `notes_append`, `open_url`, `msg_send`, `msg_inbox`, `session_spawn`, `session_succeed`, `session_kill`, `session_wait`, `session_set`, `session_attention`, `widget_get`, `widget_patch`, `needs_add`, `needs_list`, `needs_done`, `todo_add`, `todo_list`, `todo_start`, `todo_done`, `todo_block`, `todo_complete`, `board_show`, `board_order`, `board_dep`, `journal_add`, `journal_list`, `journal_import`, `handoff_write`, `handoff_show`, `session_prompts`, `session_prompt_answer`, `ci_wait`, `session_watch`, `merge_ok`, `provider_models`, `other`.

<!-- telemetry-catalog:end -->

`ui.feature` counts a dashboard feature the page reports in a batch once a minute: the PM workspace maximize and rail toggle, a prompt card answered, and a widget opened. `cli.command` and `mcp.tool` count a call that reached the gateway, by the command or tool's name (the `X-Devbox-Command` header) and how it ended (`ok`, `error`, or `refused` for a 401 or 403). An argument, a session name, a URL or a path is never sent: a name the catalog doesn't list counts as `other`.

**Performance.** `perf.status_tick_seconds` times each status-hub tick, and failed ticks count in `error.status_tick`. `perf.spawn_seconds` runs from the spawn request to the agent's first `SessionStart`, for sessions spawned on the gateway host (a remote helper's spawns are not timed yet). `perf.remote_snapshot_age_seconds` is the age of each remote session's helper snapshot at every tick. `perf.ws_reconnect{side=server}` counts terminal relays the terminal ended without a client close. `perf.terminal_switch_seconds` is measured in the PM workspace from the click on a child to its terminal's load (a terminal kept loaded counts as an instant switch), and the dashboard reports it through `POST /api/telemetry/ui` as `{name, value, fields: {env_type}}`. `perf.ws_reconnect{side=tree_stream}` counts a reconnect of the workspace's tree stream. The browser cannot see the terminal's own websocket, so terminal reconnects are counted only by the gateway. Edges are in seconds: ticks and terminal switches 0.025 to 5, spawns 0.5 to 120, snapshot age 1 to 120.

The tables above are generated. After changing the catalog, run:

```sh
python app/devbox/store/telemetry_catalog.py --json --markdown
```

That also writes `telemetry-ingest/catalog.json`. A test fails when either is out of date.

### Versioning

- Adding an event, an optional field or an enum value bumps that event's `v`.
- Removing or retyping a field bumps the schema version.
- A collector accepts its schema version and the one before.
- Update the collector before its senders. An older collector refuses a whole row that has a value it doesn't know, such as a new model family. The sender offers refused closed days again until they are 14 days old, so they arrive once the collector is updated.
- A sender below the collector's minimum schema stops sending until it is updated.

## Scrubbing

`app/devbox/store/telemetry_scrub.py` turns raw measurements into catalog values and checks each row once more before it is buffered or sent. It runs after the catalog check, in the pusher and in `devbox telemetry show`.

- **Buckets.** Durations use the catalog's fixed edges, a value on an edge falls in the bucket below it. Tokens and cost are exact daily sums, not buckets. Rows are per UTC day, so no timestamp is cut.
- **Names.** A model id maps to a catalog family, and one that is not Claude to `other`. A sent row names a skill only if it is bundled, built into Claude Code or public (`plugin:skill` is written `plugin.skill`), else `other`. Nothing is hashed with a salt, so a private skill name leaves no trace in what is sent.
- **Code location.** An exception is sent as the first 8 hex characters of the SHA-256 of the innermost devbox frame's `module:function`, which is the same on every install. With no devbox frame it is `<external>`. No path, line, message or local is read. `devbox telemetry show` also prints the readable `module:function`.
- **Rare combinations.** `fold_rare` folds a counter below 3 for the day into `other` where the field allows it. The pusher decides whether to call it.
- **Scanner.** `scan` looks at every string in a row, keys included. Any match drops the whole row and counts it under `telemetry.dropped{reason}`. The row is never redacted and sent. It matches tokens and keys, long hex and base64 runs, emails, URLs, IP addresses, absolute paths, hostnames and this machine's user and host name. The reasons are `secret`, `long_run`, `email`, `url`, `ip`, `path`, `hostname` and `identity`.

## Error and crash reports

An uncaught exception is counted as `error.exception` with three fields: where it happened (`source`: a gateway request or loop, the status hub, a remote helper, a hook, or the dashboard), its built-in exception type (a third-party class reports as its built-in base, else `other`), and the hash of the innermost devbox `module:function`. The message, the stack text, the locals and every path stay in the local log and in the bug report. A day holds at most 50 distinct type and location pairs; a further one counts as `telemetry.dropped{cap}`. A dashboard script error from a `data:` or `blob:` URL, or from a vendor script, is dropped or counted as `<external>`.

A gateway that exits with an error leaves an empty marker file in the `stats` folder of its state directory. The next start counts it as `error.crash{source: server}` and deletes it.

A row in the daily rollup looks like this:

```json
{"name": "error.exception", "fields": {"source": "hub", "exc_type": "keyerror", "frame": "9f2c41ab"}, "value": 3}
```

## Where data is kept

All of it is under `<state>/stats/` (files 0600, directory 0700), and none of it leaves the machine until pairing sends it.

- **`daily.jsonl`** is the rollup and the only buffer: one row per UTC day, kept for 400 days and at most 5 MiB. Past that the oldest closed days go first, and a row holds at most 2,000 counters and histograms. Each cut is counted as `telemetry.dropped{reason=cap}`.
- **`live.json`** holds the counters the gateway counts as they happen, and the dashboard, CLI and MCP counts. They are in memory, written every 5 minutes and when the gateway stops, and read again at start. They are merged into the rollup when it is built. When a UTC day closes, its counters are folded into its row once and removed from `live.json`. A count that arrives for a day already closed is counted as `telemetry.dropped{reason=late}` and never changes the closed row.
- **`sessions/<name>/telemetry.jsonl`** is where hooks and other code inside a session leave counters, up to 256 KiB. The gateway reads and empties it on a status tick. On a remote target the helper returns it in its snapshot (the `telemetry` feature), and an older helper returns none. These files are written whatever the consent, because they never leave the machine, and nothing in a session opens a network connection.

A counter is checked against the catalog when it is counted. A name or field the catalog doesn't declare, or a value it refuses, is counted under `telemetry.dropped{reason}` and nothing else is stored. The dashboard reports through `POST /api/telemetry/ui`: at most 50 events and 8 KiB per request, dashboard only, and only the event names the gateway allows.

## Retention and deleting

The collector keeps rows for 2 years (730 days). `devbox stats forget <install>` on the collector deletes one install's rows, and its token unless `--keep-token` is given. See [collecting other installs' numbers](usage.md#collecting-other-installs-numbers).

## Collector

The collector is a gateway you run, with **Collect from other installs** turned on ([setup](usage.md#collecting-other-installs-numbers)). Each caller has a devbox token that works on one route:

| Caller | Route | devbox token |
|---|---|---|
| A paired install | `POST /api/stats/push` | its push token, `Authorization: Bearer dbxp_…` |
| Grafana | `GET /api/stats/export` | the export token, `Authorization: Bearer dbxe_…` |

Behind Cloudflare Access, both also send an Access service token, in the `CF-Access-Client-Id` and `CF-Access-Client-Secret` headers. Give each route its own path-scoped Access application, and keep the dashboard's application on its email policy with no service token: see [Cloudflare Access](../install/cloudflare-access.md).

## See what is sent

`devbox telemetry show` prints the exact next push as indented JSON: the closed days not yet sent, then today's open row, at most 14 rows. `--day YYYY-MM-DD` shows one row. The Settings page's **View next push** shows the same body, with Copy and Download. The body is checked against the catalog first; if any part is not allowed, nothing is shown and you get the error.

`devbox telemetry export [--out FILE]` writes every day the rollup keeps, in the same shape, plus the `install` block. `devbox telemetry status` also says how many days are waiting to send.

`devbox telemetry status` also shows the collector's host, the last and next push, and whether the collector paused sending or refused the token. `devbox doctor` shows the same under `telemetry`, and on a collector behind Cloudflare Access its `warnings` say when a stats route has no Access application of its own.

None of these shows or includes the push token. Nothing is sent while telemetry is off. To delete data a collector holds, run `devbox stats forget <install>` on the collector.
