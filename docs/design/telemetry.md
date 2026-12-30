# Design: telemetry

Status: accepted (2026-12-24). This is the decision record for the telemetry epic (#292). The security side is in [the threat model](telemetry-threat-model.md).

The maintainer tunes skills, model and effort defaults, the PM workspace and the status loop by feel. They find bugs only when the bugs hit their own installs. Telemetry gives them numbers instead: which skills and models sessions use, what a PM costs compared with its workers, the cost per merged PR, the error rate per devbox version, latency, and which features get used.

## Decisions

| Topic | Decision |
|---|---|
| Scope | A **private push** between gateways one person owns. The public pipeline (Cloudflare ingest, rotating signed install ids, a first-run prompt for strangers) is **parked**, see [Parked: the public pipeline](#parked-the-public-pipeline). |
| Topology | One gateway is the **collector**. Each other gateway is a **sender** and pushes its daily rollup rows to the collector. Any gateway can be either, and a gateway with no pairing is neither. |
| Transport | HTTPS `POST /api/stats/push` to the collector's own URL, usually its Cloudflare Access hostname. It carries an Access service token when the collector is behind Access, plus a devbox push token. |
| Schedule | Hourly by default, at a random minute. Each push carries the closed days not yet accepted plus today's open row. `telemetry.push_every` can drop it to daily. |
| Payload | The daily rollup that `devbox stats` already keeps ([#624](https://github.com/cvillarr23/devbox/issues/624), `devbox/store/stats.py`), checked against a typed allowlist catalog. Every field sent is an enum, a bucket or a bounded number. Exact daily token and cost sums are allowed. |
| Skills | Skills bundled with devbox, built into Claude Code or from a public plugin are sent by name. Every other skill is sent as `other`. The local rollup keeps its real name. |
| Identity | An install name, given when the install is added on the collector, bound to a revocable push token. No install ids or signing keys. `this` is reserved for the collector's own rows. |
| Consent | Local stats need no consent. Sending starts only when the user pairs the install. `DO_NOT_TRACK=1`, `DEVBOX_TELEMETRY=0` and `[telemetry] locked` always win. |
| Retention | The collector keeps rows for 2 years. `devbox stats forget <install>` deletes one install's rows. |
| Dashboards | The collector's stats page with an install selector. A read-only export, `GET /api/stats/export`, feeds Grafana (Infinity datasource). |
| Mesh | Standalone now. The push token is shaped like a peer credential (name, scope, revoke), so it can move under the peer registry of the mesh (#313) later. |

The overview with the data-flow diagram and the UI mockups was reviewed in the design spike (#623).

## Context

When this was decided, devbox ran on a handful of gateways, all the maintainer's: a server install on Kubernetes, and a laptop with a native install and a Docker Desktop one. There were no known public users. Every merged PR ships a release at once, so anything merged reaches every install.

The epic as filed planned for strangers: an internet-facing ingest service, anonymous rotating identities, abuse budgets and a consent prompt. All of that protects people the maintainer doesn't know. With no such people yet, it would be eight tickets and a hosted service built to protect no one. What the maintainer needs now is their own installs' numbers side by side. The local report (#624) already gives each install its own numbers.

The laptop installs bind to `127.0.0.1`, so a collector can't pull from them. The laptop can't join a private overlay network, but it can always reach the server's existing Cloudflare Access hostname. That makes a push to that hostname the simplest path that works from anywhere.

## The private push

```mermaid
flowchart LR
  subgraph sender[Sender gateway]
    sessions[Sessions: hooks and helpers write sidecars] --> hub[Status hub: stats.record]
    ui[Dashboard JS: feature counts] --> hub
    hub --> rollup[stats/daily.jsonl]
    rollup --> pusher[Pusher, hourly]
  end
  pusher -->|HTTPS, proxy if any| access[Cloudflare Access]
  access --> route
  subgraph collector[Collector gateway]
    route[POST /api/stats/push] --> rows[stats/installs/NAME/daily.jsonl]
    own[Its own stats/daily.jsonl, as install this] --> page
    rows --> page[Stats page, install selector]
    rows --> export[GET /api/stats/export] --> grafana[Grafana]
  end
```

Nothing that runs inside a session opens a network connection for telemetry: not hooks, the MCP server, the CLI or remote helpers. They keep writing only the local sidecars they write today, such as `sessions/<name>/stats.json`. The gateway rolls those up, and only the gateway's pusher sends.

### The push request

```http
POST /api/stats/push
Authorization: Bearer dbxp_…               (the push token)
CF-Access-Client-Id: …                     (when the collector is behind Access)
CF-Access-Client-Secret: …
Content-Type: application/json
Content-Encoding: gzip
```

```json
{
  "schema": 1,
  "install": {"devbox_version": "0.33.0", "deploy": "native", "platform": "darwin",
              "arch": "arm64", "env_types": ["local", "ssh"]},
  "rows": [
    {"day": "2026-12-23", "v": 1, "closed": true, "counters": [], "histograms": []},
    {"day": "2026-12-24", "v": 1, "closed": false, "counters": [], "histograms": []}
  ]
}
```

- **The body never names the install.** The collector takes the name from the push token, so a sender can write only its own rows.
- **`install`** is sent once per push. It carries the version, the deploy type (`docker`, `kubernetes` or `native`), the platform (`linux` or `darwin`), the arch (`x86_64` or `arm64`) and the configured env types. Every row can then be split by version without a version field on each event. The collector stores it next to each row it accepts.
- **`rows`** are rollup rows in the shape `devbox/store/stats.py` writes: `{day, v, closed, counters: [{name, fields, value}], histograms: [{name, fields, edges, counts}]}`. There are at most 14 per push: the closed days not yet accepted, then today's open row.
- **Caps:** 64 KiB compressed, 512 KiB decompressed, 14 rows, and 2,000 counters and histograms in all. Anything larger gets 413.
- **Idempotent.** A row replaces any earlier row for the same `(install, day)`. A retry, a partial failure or the next hourly push is therefore safe to send again, and the last push of a closed day settles it.

### Responses

| Code | Meaning | The sender does |
|---|---|---|
| 200 `{accepted: [days], rejected: [{day, reason}], min_schema, pause_until?}` | Rows were validated one by one | Marks the accepted days sent and counts the rejected ones. Stores `min_schema` and `pause_until`. |
| 400 | The envelope is invalid | Drops the push and counts it. Never retries the same bytes. |
| 401 | The token is unknown or revoked | Stops pushing and shows "Unpaired by the collector" in Settings and `devbox doctor`. |
| 413 | Over a cap | Sends half as many rows on the next run. |
| 429 (with `Retry-After`), 5xx, network error | Busy or unreachable | Backs off: 1 h, 2 h, 4 h … up to 24 h, with jitter. Closed days older than 14 are dropped unsent and counted. |

The collector rejects a row, not the whole push, for an unknown event, an unknown field, a value outside its type, a `day` in the future or more than 14 days old, or a `schema` it doesn't accept. One bad row then doesn't block the days after it.

`pause_until` and `min_schema` are the collector's controls (Settings → Privacy & security → Telemetry on the collector). `pause_until` stops all pushes until that time. A sender whose schema is below `min_schema` stops and shows "update devbox to keep sending". Neither can make a sender send more, or send anything it wouldn't otherwise send.

### Transport

- **HTTPS only.** The collector URL must be `https://`. The one exception is a loopback `http://127.0.0.1` URL in tests, which needs `DEVBOX_TELEMETRY_DEV=1`. `devbox doctor` and the viewer show when that flag is set.
- **One host.** The pusher sends only to the host set at pairing. It follows no redirects.
- **Proxy and CA.** The pusher's client uses `trust_env=True` and an SSL context loaded explicitly from the CA bundle that `bin/devbox-net-env` builds (`SSL_CERT_FILE`). A corporate proxy is therefore used, never bypassed. If the proxy refuses, the push waits; there is no fallback to a direct connection. The gateway's shared `aiohttp` client doesn't set `trust_env`, so the pusher builds its own client, the way `devbox/install/updates.py` does.
- **State.** `<state>/stats/push.json` (0600) holds the pairing (`url`, `paired_at`), the days the collector accepted (`sent_days`, `sent_to`) and the pusher's schedule (`next_push`, `last_push`, `last_result`, `failures`, `retry_at`, `max_rows`, `bad_body_sha`, `withheld_days`, `counted_through`) and the collector's controls (`pause_until`, `min_schema`, `unpaired_by_collector`). Every write is under a file lock, and the pusher writes only while the pairing it read (`url` and `paired_at`) is still the current one, so a push that ends after an unpair or a new pair changes nothing. `devbox/runtime/stats_push.py` is the pusher; `devbox/store/stats_pairing.py` holds the files.
- **Off the event loop's critical path.** The pusher is its own task, started in `lifecycle` (`devbox/gateway/server.py`). It reads the rollup with `asyncio.to_thread`, has a 10 s timeout, and nothing waits on it.
- **Through Access.** The Access service token gets the request past Cloudflare Access. The push token then authorises it inside devbox. A collector that isn't behind Access needs only the push token.

### The collector

- **The route.** `POST /api/stats/push` is not `_dashboard_only`, because it is called by another gateway, not by a browser or an agent. Its own guard requires a valid push token. The token's scope is `stats.push` only, so it can call no other route. Every other `/api/*` route refuses it.
- **Tokens.** `<state>/stats/installs.json` (0600) holds `{name, token_sha256, scope, created, last_push, last_install}` for each install. A token is shown once, when the install is added. Revoking it deletes the entry, and the install's next push gets 401. Names match `[a-z0-9][a-z0-9-]{0,31}`. `this` is reserved, and so is `all`, which the stats reader uses for every install.
- **Rows.** `<state>/stats/installs/<name>/daily.jsonl` (0600) holds one row per day. A push replaces rows under a per-install file lock, written atomically, so two pushes from the same install can't interleave. The collector's own rollup isn't copied: the stats page reads it in place as install `this`.
- **Rate limit.** 12 pushes per install per hour, then 429. The pusher pushes once an hour, so only a broken or hostile sender hits it.
- **Collecting off.** Until the user turns collecting on, a push with a valid token gets 503 with `Retry-After`, so a sender backs off as it does for any 5xx. A token stays valid while collecting is off. 401 means only an unknown or revoked token, so a sender can tell "unpaired" from "not collecting".
- **Service tokens.** Behind Access, the gateway accepts a JWT without an email (a service token's) only on the push route and the export route. On every other route it is refused, whatever `DEVBOX_ACCESS_EMAILS` says, so a sender's Access credential can't open the dashboard. Access should apply the same limit first, with one path-scoped application per route ([setup](../install/cloudflare-access.md)). `devbox doctor` warns when a route is in use and `DEVBOX_ACCESS_AUD` lists one application.
- **Retention.** Rows older than 730 days are pruned on the next write for that install, and once a day for all installs. `devbox stats forget <install>` (also in Settings) deletes that install's folder and, unless `--keep-token` is given, its token.
- **Reading.** `GET /api/stats?install=<name|all>` gains the install selector. `GET /api/stats/export?since=&install=<name|all>` is the same rows, read-only, flattened to one record per value for Grafana, with `since` bounded to 400 days and the response to 50,000 records (over that it fails rather than truncating). Its guard is one export token (prefix `dbxe_`, scope `stats.read`), kept as a SHA-256 in `<state>/stats/export-token.json` (0600), apart from `installs.json`, so it is never an install. It works on no other route, and it can't push or forget. See [usage](../guide/usage.md#reading-the-numbers-from-grafana).

### Consent

There is one decision, read in this order, and the first match wins:

1. `DO_NOT_TRACK=1`: off.
2. `DEVBOX_TELEMETRY=0|off|false` or `1|on|true`.
3. `[telemetry] enabled` in config.toml when `[telemetry] locked = true`: final, and the dashboard and CLI can't change it. This is for managed machines.
4. The pairing: an install that isn't paired is off (`source: unpaired`).
5. The "Send" switch (`consent.json`), which pairing turns on.
6. Off.

The settings are entries in `devbox/store/settings_registry.py` (`Setting(..., env='DEVBOX_TELEMETRY')`). An env value shows as locked on the Settings page, the way every env-set setting already does.

Pairing is the consent. The Settings → Privacy & security → Telemetry card lists what is sent and what is never sent, has a "View next push" button that shows the exact bytes, and saves the collector URL and tokens only when the user presses "Pair and start sending". Pairing and the Send switch are `_user_action` routes, so an agent can't pair an install or turn sending on. Unpairing, or any source turning telemetry off, stops the pusher at once. Local stats are kept whatever the consent, because they never leave the machine.

The push token and the Access service token are kept in `<state>/stats/push-token` (0600), not in config.toml. They are never exported into session env.

## The catalog

`devbox/store/telemetry_catalog.py` (#295) declares every event and field. The collector validates against it, and the pusher validates again before sending. A field that isn't in the catalog can't be sent. Field types:

| Type | Sent as |
|---|---|
| `Enum(values)` | one of the values; each matches `[a-z0-9_.-]{1,48}` |
| `Int(min, max)` | an integer in range |
| `Number(min, max)` | a number in range, rounded to 6 decimals; for exact token and cost sums |
| `Bucket(edges)` | histogram counts over fixed edges, never raw samples |
| `Hash8` | 8 hex characters, e.g. an error's code location |
| `Version` | `\d+\.\d+\.\d+(-\w+)?` |
| `Bool` | `true` or `false` |

There is no free string type. The first events reuse the names the #624 rollup already writes:

| Event | Kind | Fields | Answers |
|---|---|---|---|
| `agent.session` | counter | `role`, `agent`, `env_type`, plus new `family` and `effort` | models and effort |
| `agent.tokens` | counter (`Number`) | `family`, `role`, `kind` (input, output, read, write) | models, PM vs worker |
| `agent.cost_usd` | counter (`Number`) | `family`, `role` | PM vs worker, cost per PR |
| `pr.merged` | counter | `role` | cost per PR |
| `agent.skill` (new) | counter | `skill` (a bundled, built-in or public name, else `other`), `family`, `role` | skills |
| `error.event` | counter | `kind` (stop_failure, stuck, stalled, ci_gave_up) | reliability per version |
| `error.stop_failure`, `error.tool_failure` (new, #721) | counter | `error` (an API error type); `tool` and `cause` | why things fail |
| `error.user_action` | counter | `result` | reliability |
| `error.status_tick` | counter | none | reliability |
| `error.tool_refusal` (new, #731) | counter | `tool` | calls auto mode refused, apart from failures |
| `agent.compact`, `agent.tool_failures`, `agent.subagents`, `agent.subagent_seconds` | counter | `role` | reliability |
| `agent.context_high` | counter | none (it is logged for a child in its PM's log, so the rollup doesn't know the role) | reliability |
| `error.exception` (new, #304) | counter | `source` (gateway, hub, helper, hook, web), `exc_type` (an enum of built-in exception names, else `other`), `frame` (`Hash8`) | reliability per version |
| `agent.lifetime_seconds` | histogram | `role` | sessions |
| `perf.status_tick_seconds` | histogram | none | latency |
| `perf.spawn_seconds`, `perf.terminal_switch_seconds` (new, #303) | histogram | `env_type` | latency |
| `ui.feature`, `cli.command`, `mcp.tool` (new, #301) | counter | a feature, command or tool enum; `result` for `mcp.tool` | feature usage |

`family` is what `usage.family` returns: a `usage.PRICES` key for a listed version, the model line (`opus`) for an alias or an unlisted version, `claude` for a Claude session with no known model, or `other` for a model that is not Claude. A session no agent ran in has neither `family` nor `effort`. `effort` is `low`, `medium`, `high`, `xhigh`, `max`, `off` or `default`. The optional `provider` field is a closed kind (`openrouter`, `claude_bridge`, `anthropic`, `openai`, `other`, `unknown`), never a raw id or URL. It is a field of `agent.session` only, which keeps tokens and cost at a few rows a day. Adding it to them later is a catalog change, not a redesign.

On a model provider, `agent.cost_usd` is the provider's price for each model, and never Claude's list price, even for a provider's Claude model. A model with no known price, or a provider that doesn't bill per token, adds tokens and no cost. Pi reports its own recorded per-turn cost, falling back to list price when none is recorded.

**Versioning** (written in the module docstring too):

- Adding an event, an optional field or an enum value bumps that event's `v`.
- Removing or retyping a field bumps `SCHEMA`.
- The collector accepts `SCHEMA` and `SCHEMA - 1`.
- A sender below the collector's `min_schema` stops sending.
- A collector rejects a whole row over an event it doesn't know, so update the collector before its senders.

**Skills.** The bundled set is the skills in `plugins/devbox/skills/`. The built-in set (Claude Code's own) and the public set (public plugins') are fixed lists in the catalog. Anything else, including a user's own skills and skills from a private plugin on a work machine, is sent as `other`. A salted hash was considered and rejected. It would count distinct private skills, but the maintainer can't read anything from it, and it puts an opaque value on the wire.

**Local names (#720).** `other` for everything private made the install's own Top skills useless, so the rollup keeps the real name and `telemetry_scrub.public_row` maps it when a row leaves the machine: the push, its preview, the download and, unless `telemetry.export_skill_names` allows it, the Grafana export. The catalog still lists only public names, so a send path that skipped the mapping would have its row refused, not sent. Counters that become alike are summed, so the number of private skills doesn't show either. Names come from a hook payload: they are checked against a pattern, capped in length, and a day holds at most 50 counters of private ones.

**Local model ids.** A model id can name a private deployment, so it follows the same rule. `agent.tokens` and `agent.cost_usd` keep the id in a `model` field for every model of a provider session and for every other model that isn't Claude, and Claude models on the plan stay grouped by `family`. Tokens without a cost also carry `price`: `unknown`, or `none` where nothing is billed per token. `telemetry_scrub.public_row` drops both fields and sums the counters that become alike, so what leaves is `other` or a Claude family. The Grafana export drops them whatever `telemetry.export_skill_names` says. The catalog declares neither field. A day holds at most 50 model ids, and the rest count without one. Days closed before this was recorded stay `other`.

## Where the code goes

| Piece | Module | Ticket |
|---|---|---|
| Local rollup | `devbox/store/stats.py` (exists) | #624 |
| Catalog, `validate` and `validate_row`; the user doc [guide/telemetry.md](../guide/telemetry.md) | `devbox/store/telemetry_catalog.py` | #295 |
| Consent | settings in `devbox/store/settings_registry.py`, and a `telemetry_consent()` read in `devbox/store/stats.py` | #298 |
| Pusher | `devbox/runtime/stats_push.py`, started in `lifecycle` | #634 |
| Collector store and token check | `devbox/store/stats_collector.py`, routes in `devbox/gateway/server.py` | #633 |
| Viewer | `devbox telemetry show` and "View next push": the same function as the pusher's body | #300 |
| Stats page install selector | the #624 stats page | #635 |
| Grafana export | `devbox/store/stats_export.py` (token and records), `GET /api/stats/export` in `devbox/gateway/server.py`; the datasource goes in the deployment repo | #636 |

None of these modules goes into `BUNDLE_APP_FILES` (`devbox/install/bootstrap.py`). A remote helper never imports them, and a test checks that the helper bundle, the CLI, the MCP server and `devbox-status` import no telemetry module.

## Alternatives considered

- **A LAN-only collector address** (a LoadBalancer or NodePort Service on the home network, with token auth). The traffic never leaves the house. But it needs a new Service in the deployment, and it works only on the LAN. Rejected in favour of the Access hostname, which already exists.
- **The collector pulls from each install.** Rejected: laptop installs bind to `127.0.0.1` and roam between networks.
- **Wait for the peer mesh (#313)** and ship the push as its first peer capability. That avoids building pairing twice, but the mesh is large and not yet designed. Rejected for now. The push token is shaped like a peer credential, so the mesh can adopt it.
- **Grafana only.** Rejected as the primary view: it is another thing to configure. It stays as an optional reader of the export.
- **A richer private tier** with exact skill names, repo names and unbucketed everything. Rejected: going public would need a second, stricter catalog, and a work machine's private names would leave it.

## Parked: the public pipeline

Resume this when devbox has public users who would opt in, with a revision of this record. The design as it stood:

- **Backend.** Compared at about 100 installs and one batch a day:

  | Option | For | Against |
  |---|---|---|
  | **Cloudflare Worker + D1** (the recommendation) | SQL, delete by install id, encrypted at rest, the Workers Rate Limiting binding, `wrangler secret`; this load fits the free tiers (check the current Workers and D1 limits before resuming) | another service to deploy and watch |
  | Worker + Analytics Engine | cheap time series | sampled, fixed retention, and no delete by id, which fails the delete requirement |
  | Worker + R2 raw batches | simple | every query is a scan, and raw batches keep more than needed |
  | A homelab service behind a tunnel | full control, Postgres roles | a public endpoint in front of the homelab, availability tied to it, more to run |

- **Ingest:** `https://telemetry.<maintainer domain>/v1/batch`, compiled into the client as the only host. The Worker code lives in `telemetry-ingest/` in this repo, so a catalog change and its validator land in one PR.
- **Identity (#297):** a random install id that rotates every 30 days, with a per-install Ed25519 key, trust on first use, and signed delete requests.
- **Envelope additions:** `install_id`, `key_id`, `batch_id` (replay protection) and an `X-Devbox-Signature` header. Responses: 202, 400, 401, 409 (duplicate, treated as success), 410 (deleted id: rotate), 429 and the kill switch.
- **Storage and retention:** raw rows 90 days, aggregates without install ids 2 years, batch ids 30 days. No IPs stored, at most a coarse country.
- **Abuse:** per-IP and per-install rate limits, a daily budget, a cap on new installs per IP, and outlier clipping in the rollups.
- **Consent:** the first-run prompt (#298, behind `PROMPT_ENABLED = False`), asked once and dismissed as No.
- **Dashboards (#307):** a query Worker behind Access with fixed, named queries, groups under 3 installs shown as `<3`, and an audit row per query.
- **Rollout (#308):** the maintainer's installs first, then a release that ships the prompt, with `docs/guide/telemetry.md` and an incident runbook.

The private push is built so that this is an addition, not a rewrite. The catalog, the rollup, the viewer and the consent order are the same. The public uploader would be a second push target with its own identity and envelope fields.

## If a decision is reversed

| Decision | What changes for the children |
|---|---|
| Private push → the public pipeline | Unpark #297 and #305–#308. #306 replaces or sits beside the pusher. #298 gains the first-run prompt. The catalog, rollup and viewer stay. |
| Access hostname → a LAN-only address | Only the pairing card's URL hint and a Service in the deployment change. The protocol is the same. |
| Standalone tokens → the mesh's peer registry | `installs.json` becomes peer entries with a `stats.push` scope. The route and the payload stay. |
| Exact cost → buckets | The type of `agent.tokens` and `agent.cost_usd` changes from `Number` to `Bucket`, a `SCHEMA` bump. Cost per PR becomes an estimate. |
| Hourly → daily only | Set the `telemetry.push_every` default to `24h`. The stats page loses today's partial row. |
| Skill names → `other` only | The public skill list empties. No other change. |
| 2-year retention | Change one constant and the docs. |
