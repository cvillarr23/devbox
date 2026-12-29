# Design: telemetry threat model

Status: accepted (2026-12-24). This is the threat model for [the telemetry design](telemetry.md). It covers the private push. The [parked public pipeline](#parked-the-public-pipeline) is covered briefly at the end.

The model goes element by element with STRIDE: spoofing, tampering, repudiation, information disclosure, denial of service and elevation of privilege. Each threat names the mitigation and the ticket that owns it, or is listed as an accepted risk with the reason. A ticket's tests prove its mitigations, so a mitigation with no test isn't done.

## What is protected

- **The user's work.** Repo, branch, session and file names, prompts, transcripts, code, paths, hostnames, URLs, tokens and env values. None of these may leave an install through telemetry. This matters most for a work machine, whose data belongs to an employer.
- **The credentials telemetry adds.** The push token and the Access service token on a sender, the token hashes on the collector, and the export token.
- **The collector's other data.** The collector is an ordinary gateway, with sessions, secrets and a dashboard. A push must not reach any of it.
- **The numbers themselves.** Their integrity matters: one install's numbers mustn't be able to overwrite another's.

## Trust boundaries

| | Boundary | Who is on the far side |
|---|---|---|
| B1 | A session → its gateway | Agents, hooks, the CLI and the MCP server. They run as the same OS user as the gateway and can read its state directory. |
| B2 | The browser → the gateway | The dashboard. Dashboard-only routes refuse the control socket and a non-GET without the dashboard `Origin`. `_user_action` routes also refuse agents. |
| B3 | The gateway → the internet | DNS, a proxy if there is one, TLS and Cloudflare. |
| B4 | Cloudflare Access → the collector's push route | Anything that holds a valid Access service token: in practice, only the paired senders. |
| B5 | The collector's store → readers | The stats page in the collector's dashboard, `devbox stats` and sessions over the control socket or the helper relay, and Grafana with an export token. |

## Elements

### E1. Instrumentation and the local rollup (sender, B1)

Hooks and helpers write sidecars such as `sessions/<name>/stats.json`. The status hub rolls them up into `<state>/stats/daily.jsonl` (#624, #299). The rollup is the source of everything a push sends.

| | Threat | Mitigation | Owner |
|---|---|---|---|
| S | A session writes a fake sidecar to change its counts | Accepted: a session can already do anything its user can. The worst case is wrong numbers about the user's own install. | accepted |
| T | A sidecar carries a free string (a skill name, a path, a branch) into a counter field | `stats.record` takes only enum values from fixed tuples, and anything else becomes `other`. A skill's name is the one exception: it is kept only if it matches a name pattern of at most 100 characters. The pusher validates every row with the catalog again before sending. | #624, #295, #720 |
| R | It's unclear later what was counted | The viewer shows the stored rows byte for byte. | #300 |
| I | A secret or a piece of PII ends up in a row | No free string type in the catalog. The local rollup keeps a private skill's name; `telemetry_scrub.public_row` makes it `other` before a row is sent, and the catalog refuses a row where that didn't happen. A send-time scanner rejects a row that matches a token, email, path, URL or host pattern, even inside an allowed field, and counts the rejection. | #295, #296, #720 |
| D | A runaway session writes many events | Counters are sums per day and enum tuple, so the row's size is bounded by the catalog, not by the event count. Private skill names are capped at 50 counters a day. | #624, #720 |
| I | A session this gateway runs reads private skill names and model ids through `GET /api/stats` or the helper relay | Accepted: these are the user's own sessions. One on the same machine can read the rollup and the transcripts directly. One on a remote target or in a workers pod cannot, so the relayed answer takes the names to that machine. | accepted |
| E | Telemetry code runs inside a session or a remote helper | No telemetry module is in `BUNDLE_APP_FILES`. A test checks that the CLI, the MCP server, `devbox-status` and the helper import no telemetry module, and that sessions get no `DEVBOX_TELEMETRY*` or push-token env. | #634 |

### E2. Pairing and the sender's telemetry settings (B2)

The Settings → Privacy & security → Telemetry card, `devbox telemetry pair|unpair`, and `<state>/stats/push.json` and `push-token`.

| | Threat | Mitigation | Owner |
|---|---|---|---|
| S | An agent pairs the install with a collector it controls, or turns sending on | Pairing, the Send switch and unpairing are `_user_action` routes. A request from the control socket or without the dashboard `Origin` gets 403. | #634 |
| T | An agent edits `push.json` to point it at another host | Accepted with a limit: the agent runs as the gateway's user and could already send the data anywhere itself. The pusher sends only catalog-valid rows, so a hostile collector learns no more than an honest one would. | accepted |
| R | It's unclear when sending started | Pairing and unpairing write an event log entry, and `devbox doctor` shows the collector host and the last push. | #634 |
| I | The push token leaks through config, the report, logs or session env | It is kept in `<state>/stats/push-token` (0600), not in config.toml. It is never logged or exported to session env. `devbox doctor` and the report show only whether a token is set. | #634 |
| I | An agent reads `push-token` from the state directory | Accepted: everything in the state directory is readable by the same user. With the token, someone can push fake rows as this install, which the collector's revoke handles. It can't read anything. | accepted |
| D | Sending can't be turned off | `DO_NOT_TRACK=1`, `DEVBOX_TELEMETRY=0` and `[telemetry] locked` always win, then Unpair. Each stops the pusher at once. | #298 |
| E | A managed machine's policy is overridden from the dashboard | `[telemetry] locked` and env values show as locked and can't be changed from the dashboard or CLI. | #298 |

### E3. The pusher and the transport (B3)

`devbox/runtime/stats_push.py`: an hourly task, HTTPS to the paired host only, through the proxy if there is one.

| | Threat | Mitigation | Owner |
|---|---|---|---|
| S | DNS or the network points the collector's name somewhere else | HTTPS only with certificate checks against the CA bundle. There is no plain-http fallback, and loopback http needs `DEVBOX_TELEMETRY_DEV=1`, which the viewer and doctor show. | #634 |
| S | A redirect sends the push to another host | The client follows no redirects. | #634 |
| T | A proxy changes the body | TLS ends at Cloudflare. A corporate TLS-inspecting proxy can change it, but it sees and can alter only catalog rows, and the collector validates them again. | #634, #633 |
| I | A corporate proxy reads the push | Accepted: it sees the collector's host and catalog fields only, which is the point of the strict catalog. A user who doesn't want that doesn't pair the work machine. | accepted |
| I | The proxy is bypassed, so the traffic skips a policy the employer relies on | The client uses `trust_env=True` and never falls back to a direct connection. | #634 |
| D | An unreachable collector slows the gateway | Its own task, a 10 s timeout, reads off the event loop, nothing waits on it, and backoff up to 24 h. | #634 |
| D | The collector is flooded after an outage | At most 14 rows a push, idempotent rows, jittered backoff, and `pause_until`. | #634, #633 |
| E | A collector reply makes the sender send more, or run something | The only reply fields acted on are `accepted`, `rejected`, `min_schema` and `pause_until`, and each can only narrow or stop sending. | #634 |

### E4. Cloudflare Access and the collector's push route (B4)

`POST /api/stats/push` on the collector.

| | Threat | Mitigation | Owner |
|---|---|---|---|
| S | Someone without a pairing pushes | Access requires the service token first. The route then requires a push token whose SHA-256 is in `installs.json`, with scope `stats.push`. | #633 |
| S | A paired install writes another install's rows | The install name comes from the token, never the body. | #633 |
| T | Malformed or oversized input | Caps: 64 KiB gzip, 512 KiB decoded, 14 rows, 2,000 counters and histograms, otherwise 413. A bad envelope gets 400. Each row is checked with `telemetry_catalog.validate`, and dates more than 14 days old or in the future are rejected. | #633, #295 |
| T | A decompression bomb | The body is decompressed as a stream and stopped at the decoded cap. | #633 |
| T | Two pushes from one install interleave | Per-install file lock and atomic writes. | #633 |
| R | It's unclear who pushed a row | The store records `last_push` and `last_install` per install. Each row is bound to the token's install. | #633 |
| I | The push token works on other routes | Every other `/api/*` route refuses a push token. It can't read anything, not even its own rows. | #633 |
| D | A broken or hostile sender pushes too often | 12 pushes per install per hour, then 429 with `Retry-After`. Revoke stops it. | #633 |
| E | The route becomes a way into the collector's dashboard or sessions | The route isn't `_dashboard_only` but has its own guard. It writes only under `<state>/stats/installs/<name>/`, where `<name>` matches `[a-z0-9][a-z0-9-]{0,31}` and is never taken from the request. | #633 |
| E | A leaked service token is tried on the collector's other paths | The token is only in the policy of an Access application scoped to its route ([setup](../install/cloudflare-access.md)), so Access stops it on every other path. The gateway also refuses a JWT without an email there. `devbox doctor` warns when only one application is listed. | #680 |

### E5. The collector's store (`<state>/stats/`)

`installs.json`, `installs/<name>/daily.jsonl` and the collector's own `daily.jsonl`.

| | Threat | Mitigation | Owner |
|---|---|---|---|
| T | A session on the collector edits the stored rows | Accepted: same-user access, as for E1. | accepted |
| I | Tokens leak from the store | It holds only SHA-256 hashes of tokens. A token is shown once, when it is created. Files are 0600. | #633 |
| I | Data is kept longer than promised | Rows older than 730 days are pruned on write and daily. `devbox stats forget <install>` removes an install's folder and its token. | #633 |
| D | The store fills the disk | Rows are bounded per day and install, and there are at most a few installs. | #633 |

### E6. Readers: the stats page and the export (B5)

| | Threat | Mitigation | Owner |
|---|---|---|---|
| S | Someone reads the stats without the dashboard | `GET /api/stats` is read-only and reachable from the dashboard and the control socket, on purpose, so `devbox stats` works; the install selector (`?install=`) keeps that guard. Over the network it needs the gateway's normal access auth. The export needs the export token (scope `stats.read`), in every auth mode. | #624, #635, #636 |
| I | A session on the collector reads every paired install's numbers through the control socket | Accepted: the rows are catalog-only, and the session runs as the same user, as for B1, so it could read the store files directly anyway. | accepted |
| I | Grafana or its datasource leaks the export token | It is kept in the deployment's secret store, not the repo. It can only read the exported rows, which name private skills only when `telemetry.export_skill_names` is on (off by default, and agents can't change settings). It is revoked from Settings. | #636 |
| E | The export token pushes or forgets | It is refused on every route but the export, and the push token is refused on the export. | #636 |
| E | A service token opens the dashboard through the export route | A JWT without an email passes Access only on the push and export routes, and each route then checks its own token. | #636 |
| I | The export token leaks from the collector's store | `export-token.json` (0600) holds only its SHA-256. There is one token, revoked from Settings. | #636 |
| D | A large export ties up the gateway | `since` is at most 400 days and the response 50,000 records; the work runs off the event loop and needs the token. | #636 |
| T | A reader renders a stored value as HTML | Values are enums, numbers and, from this install, skill names that match a name pattern. The page renders them as text through the shared components. | #635 |

## Accepted risks

- **Same-user access.** Agents run as the same OS user as the gateway (see B1). They can read the push token and edit local rows or the collector's store. The worst they can do through telemetry is push fake catalog rows as their own install, or change numbers about the user's own installs. The collector's revoke handles the first. This is no worse than what an agent can already do on the machine.
- **Sessions on the collector read every install's numbers.** `GET /api/stats` is open to the control socket so `devbox stats` works, sessions on remote targets and workers pods get the same through the helper relay, and with `?install=` it serves every paired install's rows. They are catalog-only counts; a session on the gateway's machine can read the store files anyway, one on a target cannot.
- **A compromised sender** can forge only its own rows, and only in catalog shape. Revoke it on the collector, then `devbox stats forget` it.
- **A corporate proxy** sees the collector's host, the push times and the catalog fields. Pairing a work machine accepts this.
- **Cloudflare** ends TLS for the collector's hostname, so it sees the same catalog fields. The collector's dashboard already goes through it.

## Parked: the public pipeline

The public design ([parked](telemetry.md#parked-the-public-pipeline)) adds threats from strangers. They are listed here so they're not forgotten when it resumes:

| Threat | Mitigation in the parked design | Owner |
|---|---|---|
| Forged batches for another install | A per-install Ed25519 key, trust on first use, signed batches | #297, #306 |
| Replay | `batch_id`, kept for 30 days | #305 |
| Tracking one user over time | An install id that rotates every 30 days. No IPs stored, at most a coarse country. | #297, #305 |
| Data poisoning and abuse | Per-IP and per-install rate limits, a daily budget, a cap on new installs per IP, and outlier clipping in rollups | #305 |
| Re-identification from small groups | Groups under 3 installs are shown as `<3`, and queries are named, fixed and audited | #307 |
| The right to deletion | Signed delete requests, and a 410 for a deleted id | #297, #305 |
| A consent prompt that nags or defaults on | Asked once, dismissed as No, and env and `locked` still win | #298 |

Reopen this model, with a new revision, before any of those tickets resumes.

## Reporting a problem

See [SECURITY.md](../../SECURITY.md).
