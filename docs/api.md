# HTTP API

The gateway's HTTP API, for native clients such as the desktop app. This page says what the code sends; where
another page differs, the code (`app/devbox/gateway/server.py`) is right. Every `/api/` route is listed here, and
`tests/repo/test_api_doc.py` fails when one is missing.

Call [`GET /api/info`](#gateway-info) first and hide what the gateway's `features` does not list.

- [Conventions](#conventions)
- [Gateway info](#gateway-info)
- [Sessions](#sessions)
- [Prompts, input and messages](#prompts-input-and-messages)
- [Links, browser and environments](#links-browser-and-environments)
- [Relayed operations](#relayed-operations)
- [Event streams](#event-streams)
- [Listening ports](#listening-ports)
- [Terminal websocket](#terminal-websocket)
- [Terminal viewers](#terminal-viewers)
- [Other routes](#other-routes)

## Conventions

### Authentication

Every route except `GET /healthz` and `/login` needs credentials. What they are depends on the gateway's
`auth_mode`, and on the listener the request arrives on. `POST /api/stats/push` and `GET /api/stats/export` take
their own token instead of the access token, and that token is 401 on every other route.

| Mode | Send |
|---|---|
| `token` | `Authorization: Bearer <access token>`, or the `devbox_session` cookie |
| `cloudflare-access` | the `Cf-Access-Jwt-Assertion` header, or the `CF_Authorization` cookie. `/login` is not open in this mode |
| `proxy` | nothing to the gateway: the proxy in front authenticates |

- `POST /login` with JSON `{"token": "..."}` answers `{"ok": true}` and sets the `devbox_session` cookie
  (`HttpOnly`, `SameSite=Strict`). A wrong token is 401; a body that is not JSON is 415.
- `DEVBOX_TOKEN_PORT` adds a second listener that always uses token auth, whatever `auth_mode` says. See
  [configuration](reference/configuration.md).
- The gateway's Unix control socket needs no credentials. It is for agents, so routes marked **dashboard** or
  **user action** below refuse it.
- A missing or wrong credential on `/api/` is 401 `{"error": "Authentication required"}`. On the
  [terminal websocket](#terminal-websocket) it is a 302 to `/login` in `token` mode, and 401 in Access mode. In Access mode, an Access
  service token (no email) is accepted only on telemetry routes, and `DEVBOX_ACCESS_EMAILS` limits who gets in.

### Origin and content type

- A request whose `Origin` header does not match its `Host` is 403.
- A non-GET request on a **dashboard** or **user action** route must send `Origin`. A native client sends
  `Origin: <gateway origin>`, for example `Origin: https://devbox.example.com`. The check is a CSRF guard for
  browsers. It does not authenticate a client: any program can send the header.
- Every request other than `GET` and `HEAD` must send `Content-Type: application/json`, or it is 415. A `DELETE`
  without a body is the exception. Bodies are at most 2 MiB.

### Who may act

- **dashboard**: refused on the Unix socket (403), and a non-GET needs `Origin`.
- **user action**: dashboard, and when `DEVBOX_USER_ACTIONS=access-only` the caller must also be authenticated by
  Cloudflare Access or the proxy, so a token caller is 403. The default is `all`.

### Client identity

Send `X-Devbox-Client: desktop/<version>`, for example `desktop/1.4.0` (`x.y.z` with an optional `-` or `+`
suffix, at most 64 characters). The `user_action` audit record of an action then carries `"client"` with that value,
beside `viewer`. Any other value is not recorded. The CLI and the MCP server send `cli` and `mcp`, which are only
counted.

### Errors

Errors raised by a handler are JSON `{"error": "..."}` unless noted. A 403 from the **dashboard** and **user
action** checks and most 404s have a plain-text body.

| Status | Meaning |
|---|---|
| 400 | invalid JSON, a missing or wrong field, or a refused request |
| 401 | no valid credential |
| 403 | wrong `Origin`, or the caller may not do this |
| 404 | unknown session or route. For a session handed over to a successor: `{"error", "successor"}` |
| 409 | a stale write. The body carries the current state (below, per route) |
| 415 | not `application/json` |
| 423 | the user is typing in that terminal |
| 501 | the remote target's helper is too old for this |
| 503 | a remote target is offline, or the operation failed |

## Gateway info

`GET /api/info`

```json
{"version": "0.32.44", "features": ["events-stream", "answer", "input", "messages", "links", "ports", "terminal-viewers",
              "view-only-terminals", "uploads", "terminal-uid", "browser"],
 "auth_mode": "token", "user_actions": "all", "token_port": false,
 "public_url": "https://devbox.example.com", "server_time": 1767614405.2}
```

- `features` lists what this gateway has; `browser` only when it has its own Chrome. Whether this caller may act is
  `user_actions`, not `features`.
- `token_port` says whether the second token listener exists. `public_url` is `""` when unset. `server_time` is
  epoch seconds, as are all times in this API.

## Sessions

A session name is 1 to 64 letters, digits, `_` or `-`. Routes under `/api/sessions/{name}` answer 404 for an unknown
name.

### List, create, read, end

`GET /api/sessions` answers an array of session entries.

`POST /api/sessions` with `{"name", "environment"?, "cwd"?, "title"?, "description"?, "color"?}` answers the new
entry. An existing name is 400 (use reconnect).

`GET /api/sessions/{name}` answers one entry. `DELETE /api/sessions/{name}` ends the session and answers 204.

A session entry holds:

| Fields | |
|---|---|
| `name`, `port`, `environment`, `env_type` | identity. `uid` (below) addresses the [terminal](#terminal-websocket) |
| `connection` | `starting`, `connected`, `disconnected`, `failed` (its terminal did not start) or `stopped` (the gateway restarted and has not restored it); `restore_status` while the gateway restores it |
| `status` | `waiting`, `working`, `done`, `unavailable` or `idle` |
| `title`, `description`, `color`, `cwd`, `kind`, `parent`, `parent_gone`, `uid`, `parent_uid`, `work_item`, `prs`, `handoff`, `auto_nudge`, `auto_approve_plans`, `merge_policy`, `messages`, `layout` | stored settings. `kind` is `""` or `shell`; `parent` is `""`, `session` or `session:pane` |
| `started_at`, `last_activity_at`, `agent_names`, `folders`, `repositories` | details |
| `unread`, `needs_open`, `todo`, `blockers`, `pr_list`, `ci_wait`, `usage`, `provider` | counters and cards |
| `attention`, `rollup`, `work_item_shown` | see [attention](design/attention.md) |
| `stuck`, `view_url`, `links`, `cwd_missing`, `resume` | present only when they apply. `links` is a Kubernetes session's [observability links](reference/configuration.md#observability-links), `[{"label", "url"}]` |

`POST /api/spawn` starts a session with an agent in it. The body takes `agent` (`claude` or `codex`), `name`,
`environment`, `cwd`, `model`, `effort`, `permission_mode`, `provider`, `prompt`, `issue`, `workflow`, `auto_nudge`,
`auto_approve_plans` and `parent`, all optional. It answers
`{"name", "url", "parent", "cwd", "environment", "provider"?, "model"?, "warning"?}`. With `parent` (a session name)
it is **dashboard**, starts a child and is audited; an unknown parent is 400. `model: "auto"` on a provider
[picks a low-cost model](reference/providers.md#automatic-model), and the reply's `model` is the one picked.

`POST /api/sessions/{name}/reconnect` with `{"force"?}` answers the entry. It is 400 when the session is already
connected (without `force`), or when its environment now points elsewhere.

### Settings of a session

`GET /api/sessions/{name}/meta` answers the stored settings plus `cwd`.

`PATCH /api/sessions/{name}/meta` takes any of those settings and answers them all. An unknown field or a bad value
is 400; `kind` and `merge_policy` cannot be set here.

`POST /api/sessions/{name}/work` with `{"title"?, "issue"?, "add_pr"?, "remove_pr"?, "auto_nudge"?,
"auto_approve_plans"?}` answers `{"title", "work_item", "prs", "auto_nudge", "auto_approve_plans"}`.

`POST /api/sessions/{name}/merge-policy` (**user action**) with `{"policy": "off" | "auto-merge" |
"merge-when-ready" | "merge-on-pm-ok"}` answers `{"merge_policy"}`.

### Status

`GET /api/sessions/{name}/status`

```json
{"state": "waiting", "connection": "connected", "unread": 1, "ci_wait": null,
 "agents": [{"pane": "0", "agent": "claude", "state": "waiting", "since": 1767614405.0}]}
```

Agents carry more fields, and the object can also hold `stuck`, `usage`, `provider` and `resume`. For an offline
remote target `state` is `unavailable`.

`POST /api/sessions/{name}/status/ack` with `{}` marks the session viewed and answers its status.

### Notes, events, widgets

`GET /api/sessions/{name}/notes` answers `{"content", "version"}`.

`PUT /api/sessions/{name}/notes` with `{"content", "base_version"?}` answers `{"version"}`. With a `base_version` that
is no longer current it is 409 `{"error": "notes changed", "content", "version"}`.

`GET /api/sessions/{name}/events?type=&limit=` answers `{"events": [...]}`, oldest first, 100 by default. Each event
has `type` and its own fields, for example `user_action`.

`GET /api/sessions/{name}/git` answers the checkout where the session's most recently active agent is, else the
session's directory: `{"state": "ok", "cwd", "root", "head", "branch", "detached", "upstream", "ahead", "behind",
"changed", "conflicts", "untracked", "stashes", "worktrees", "more_worktrees", "repo_url", "branch_url"}`, or
`{"state": "none", "cwd"}` outside a git checkout. An answer is cached for 5 seconds. It is 503 when the remote target
is offline, 501 when its helper needs `devbox env bootstrap`, and 502 when git fails or takes too long.

`GET /api/sessions/{name}/widgets` answers `{"widgets": {<id>: {..., "rev"}}}`.

`GET /api/sessions/{name}/widgets/{widget}?scope=session|subtree&type=&limit=` reads one widget.

`PUT /api/sessions/{name}/widgets/{widget}` takes `{"content", "base_version"}` (text widgets) or
`{"items", "base_rev"}`; a stale base is 409 with the current document.

`PATCH /api/sessions/{name}/widgets/{widget}` takes `{"ops": [...]}`. `PUT` and `PATCH` are 403 on the Unix socket.
Widget documents are described in [PM workspace](design/pm-workspace.md).

### Parents and children

`POST /api/sessions/{name}/adopt` (**user action**) with `{"parent"}` answers `{"child", "parent"}`.

`POST /api/sessions/{name}/detach` (**user action**) with `{}` answers `{"child", "parent": ""}`.

`GET /api/sessions/{name}/membership` (**dashboard**) answers
`{"requests": [{"id", "child", "parent", "direction", "created_at"}]}`: adoptions a PM asked for.

`POST /api/sessions/{name}/membership/accept` (**user action**) with `{"id"}` answers `{"child", "parent"}`.

`POST /api/sessions/{name}/membership/decline` (**user action**) with `{"id"}` answers `{"declined": true}`.

`POST /api/sessions/{name}/shell` (**dashboard**) opens a scratch shell beside the session and answers
`{"name", "parent", "kind": "shell", "port", "cwd", "environment"}`.

### Typing lease

Take the lease while the user types into a terminal, so devbox does not type into it at the same time.

`POST /api/sessions/{name}/typing` (**dashboard**) with `{"holder", "via"?}` answers `{"holder", "until"}`. `holder`
is an id of 1 to 128 characters that the client picks per terminal. The lease lasts 15 seconds: renew it at least
every 5 while the user types. `via` names the page's session when it is not `{name}`, for the audit.

`POST /api/sessions/{name}/typing/release` (**dashboard**) with `{"holder"}` answers `{"released"}`.

## Prompts, input and messages

The pending prompts of a session are in its [stream node](#event-streams) as `prompts`; their shape is in
[PM workspace, section 4](design/pm-workspace.md).

`POST /api/sessions/{name}/prompts/{prompt_id}/answer` (**user action**) answers a prompt. The body is one of:

- `{"choice": "<id>", "text"?}` for a permission, plan or trust prompt
- `{"choice": "no_note", "text": "..."}` to refuse with a note
- `{"answers": {"<question>": "<label>"}}` for questions
- `{"text": "..."}`

`via_pm` (a PM's session name) records that the user answered from that PM's page.

`POST /api/sessions/{name}/input` (**user action**) with `{"text", "pane"?, "via_pm"?}` types one line into an idle
agent.

Both answer:

| Status | Body |
|---|---|
| 200 | `{"result": "delivered"}` |
| 400 | invalid body, or `No agent is running in <name>` |
| 409 | `{"error": "stale", "prompt", "reason"}`: the prompt changed, or the agent is not idle |
| 423 | `{"error": "busy", "reason"}`: the user is typing, or it is being answered |
| 501 | the remote helper is too old |
| 503 | `{"error": "target offline"}`, or why delivery failed |

`POST /api/sessions/{name}/messages` (**user action**) sends a devbox message as the user. The body is
`{"kind", "body", "to"?, "to_pane"?, "urgency"?}`. `kind` is `update`, `question`, `blocker`, `contract`, `review`,
`done` or `github`; `urgency` is `urgent` or `quiet`. `to` is `pm` (the default: `{name}` itself), `children` or a
session name. It answers `{"delivered": [{"to", "id", "delivery"}]}`; `id` is null while a message is queued for an
offline target.

`GET /api/sessions/{name}/messages?with=OTHER` (**dashboard**) answers `{"messages": [...]}`, the thread with `OTHER`
(default `user`). Each message has `id`, `at`, `kind`, `body`, `from`, `to`, `direction` and `read_at`.

With `?threads=1` it answers `{"threads": [{"name", "live", "unread", "last_at"}]}`: the other sessions that wrote
to this one.

`GET /api/messages/edges` (**dashboard**) answers `{"edges": [{"from_uid", "to_uid", "count", "last_at"}]}`: how many
messages each running session's agents sent another running session, and when the last one went. It never holds
message text. The dashboard's own messages and the gateway's notices are not counted.

`POST /api/sessions/{name}/uploads` (**user action**) writes a file into the session's working directory, as
`.devbox-uploads/{name}/<file name>`, a chunk per request:
`{"id", "name", "size", "offset", "data"}`. `id` is 32 hex digits the client picks for the file, `size` the whole
file's bytes (at most 25 MiB) and `data` up to 512 KiB in base64, starting at byte `offset`. It answers
`{"received"}`, the bytes that have arrived. The next chunk starts there, also after a chunk was lost or sent twice.
Once all have, it answers `{"received", "path", "name"}`: devbox picks the final name, which keeps only letters, digits,
`.`, `_` and `-` and gets a number when it is taken. It is 413 for a larger file, 400 when the unfinished file or the
working directory is gone, 503 when the remote target is offline, and 501 when its helper needs `devbox env bootstrap`.

`DELETE /api/sessions/{name}/uploads/{upload_id}` (**user action**) drops an unfinished upload and answers
`{"cancelled": true}`.

## Links, browser and environments

A link is a URL an agent asked the viewer to open. The viewer claims it, opens it and acknowledges it. `viewer` is an
id the client picks and keeps.

`GET /api/sessions/{name}/links?viewer=ID&active=1` answers
`{"links": [{"id", "session", "url", "status", "owner", "lease_until", "created_at", "can_claim"}],
"browser": {"running", "available"}, "last_remote_open"}`. `active=1` says this viewer is in front of the user.

`POST /api/sessions/{name}/links/claim` with `{"id", "viewer"}` answers `{"claimed": false}` or
`{"claimed": true, "url"}`. A claim lasts 30 seconds.

`POST /api/sessions/{name}/links/ack` with `{"id", "viewer", "status": "opened" | "blocked" | "dismissed"}` answers
`{"status"}`.

`GET /api/browser` answers `{"running", "available"}`, the gateway's own Chrome.

`POST /api/browser` with `{}` starts it and `DELETE /api/browser` stops it; both answer the same object. Its screen
is the websocket under `/browser/`, which is 503 while it is stopped.

`GET /api/environments` answers `[{"name", "type", "default", "config", "source", "shadows"}]`.

## Relayed operations

These are what the `devbox` CLI does for the session `{name}`. Each is a `POST` with a JSON body; a failed check is
400. On the Unix socket `kill` and `wait` are limited to the session's own descendants; over HTTP they are not.

| Route | Body | Response |
|---|---|---|
| `POST /api/sessions/{name}/open` | `url`, `target`? (`local`, `remote`, `auto`) | `{"id", "status": "pending", "target", "message"}` or `{"status": "opened", "target"}` |
| `POST /api/sessions/{name}/forward` | `port` | `{"url": "http://127.0.0.1:N", "port", "target": "remote"}`. The address is on the gateway's loopback |
| `POST /api/sessions/{name}/auth-register` | `port`?, `url`? | `{"ok": true}` |
| `POST /api/sessions/{name}/doctor` | none | the doctor report, the session's status, `session`, `environment`, `github` |
| `POST /api/sessions/{name}/spawn` | as `POST /api/spawn`, plus `worktree`, `pane` | the spawn result; `{name}` is the parent |
| `POST /api/sessions/{name}/models` | `provider`?, `environment`? | `{"provider", "environment", "pick", "candidates", "limits", "score_source", "reason"?}`: what `model: "auto"` [picks now](reference/providers.md#automatic-model) |
| `POST /api/sessions/{name}/kill` | `names`, `children`?, `self`?, `dry_run`?, `delay`? | `{"ended": [...]}` or `{"would_end": [...]}` |
| `POST /api/sessions/{name}/wait` | `names`, `state` (`done`, `idle`, `waiting`, `working`, `ended`), `timeout`? (at most 20 s), `continuing`? | `{"reached", "states", "unknown"}` |
| `POST /api/sessions/{name}/msg-send` | `to`, `kind`, `body`, `urgency`?, `from_pane`? | `{"delivered": [...]}`, sent as the session |
| `POST /api/sessions/{name}/msg-config` | `session`, `nudge`?, `quiet`?, `reset`? | `{"session", "setting", "nudges"}` |
| `POST /api/sessions/{name}/msg-who` | `from_pane`? | `{"me", "parent", "children", "siblings", "sessions"}` |
| `POST /api/sessions/{name}/events` | `type`?, `limit`? | `{"events": [...]}` |
| `POST /api/sessions/{name}/dotfiles-status` | `refresh`? | `{"text", "files", "file_count", "checked_at", "running"? or "last"?}`: what `devbox dotfiles status` prints; read-only |
| `POST /api/sessions/{name}/stats` | `since`?, `install`?, `days`? | as `GET /api/stats`, without `days` unless asked; refused over about 500 KB |
| `POST /api/sessions/{name}/membership` | `action` (`adopt`, `detach`), `session`?, `parent`? | `{"child", "parent"}`, or `{"requested", "child", "parent"}` when the user must accept |
| `POST /api/sessions/{name}/prompts` | `child`? | `{"prompts": {<descendant>: [...]}}` |
| `POST /api/sessions/{name}/prompt-answer` | `child`, `prompt_id`, `choice`, `text`? | a PM answering a child's plan; refused unless `pm.approve_child_plans` is on |
| `POST /api/sessions/{name}/widget` | `action` (`list`, `get`, `set`, `patch`), `widget`, `session`?, and the widget route's fields | the widget route's response |
| `POST /api/sessions/{name}/session-set` | as `.../work` | as `.../work` |
| `POST /api/sessions/{name}/attention` | `action` (`dismiss`, `snooze`, `seen`, `unseen`, `workflow`), `for` (`30m`, `1h`, `2d`, `tomorrow` or epoch seconds) or `next_event` with `snooze`, `workflow`, `base_rev`?, `session`? | `{"session", "attention"}`; a stale `base_rev` is 409, a session with no status yet 503 |
| `POST /api/sessions/{name}/wait-ci` | `action` (`add`, `list`, `cancel`), `pr`?, `timeout`?, `pane`? | `{"wait"}`, `{"waits"}` or `{"cancelled"}` |
| `POST /api/sessions/{name}/merge-ok` | `pr`, `sha` or `revoke`: the PM `{name}`'s OK on a direct child's PR | `{"pr", "sha", "ok"}` |
| `POST /api/sessions/{name}/watch` | `action` (`add`, `list`, `cancel`), `what` (`child`, `pr`, `run`), `target`, `until`, `timeout`?, `pane`?, `ids`? | `{"watch"}`, `{"watches"}` or `{"cancelled"}` |
| `POST /api/sessions/{name}/board` | none | `{"root", "title", "rev", "items", "efforts", "stale", "ended", "decisions"}` |
| `POST /api/sessions/{name}/succeed` | `notes`?, `name`?, `agent`?, `model`?, `effort`?, `permission_mode`?, `provider`?, `timeout`? | `{"successor", "url", "parent", "moved", "failed", "timeout", "warning"?}` |
| `POST /api/sessions/{name}/notes-command` | `action` (`cat`, `append`, `write`), `content` | `{"content", "version"}` for `cat`, else `{"ok": true}` |

## Event streams

Server-sent events (`Content-Type: text/event-stream`).

`GET /api/events` covers every session on the gateway.

`GET /api/sessions/{name}/tree/events?depth=0..10` covers `{name}` and its descendants (depth 2 by default), and ends
when `{name}` goes.

`GET /api/sessions/{name}/tree?depth=0..10` answers the same snapshot once: `{"rev", "root", "nodes", "ended"}`.

Every connection starts with a fresh snapshot. `Last-Event-ID` is ignored, so reconnecting is enough. A `: ping`
comment comes every 25 seconds. A gateway serves at most 64 streams; past that it is 503.

| Event | Data |
|---|---|
| `snapshot` | `{"rev", "nodes": {<name>: node}}`, plus `root` and `ended` on a tree stream |
| `patch` | `{"rev", "nodes": {<name>: node or null}}`: whole changed nodes; `null` means it left |
| `action` | `{"target": "name:pane", "prompt_id", "result": "delivered", "via"}` |
| `link` | `{"session", "id", "created_at"}`: a new link to claim |
| `attention` | below |

A node holds `name`, `uid`, `title`, `parent`, `parent_gone`, `kind`, `handoff`, `auto_nudge`, `auto_approve_plans`,
`children`, `environment`, `connection`, `state`, `stuck`, `agents`, `prompts`, `unread`, `last_activity_at`,
`branch`, `ports` (see [Listening ports](#listening-ports)), `usage`, `provider`, `typing`, `typing_by`, `last_remote_open`, `links`, `link_ids`, `pr`, `prs`,
`work_item`, `ended_at`, `ci_wait`, `waiting_on`, `holding`, `needs_open`, `todo`, `blockers`, `widget_revs`,
`attention`, `rollup` (on a PM) and, on a tree stream, `depth`.

`attention` is sent when a session has stayed at level `needs` for 5 seconds, once each time it enters it:

```json
{"session": "billing-api", "level": "needs", "reason": "plan", "at": 1767614405.0,
 "prompt_id": "0-17", "prompt_type": "plan", "pm": "pm-billing"}
```

`ref` is present when the cause names something, such as a PR. `prompt_id`, `prompt_type` and `pm` (`""` without a
parent) come only when `reason` is `prompt`, `question` or `plan` and there is a prompt record. See
[attention](design/attention.md).

## Listening ports

With the `ports` feature, every node of the streams and the tree snapshot carries `ports`: the TCP ports that the
session's processes listen on, on loopback or on every address. Session entries and `/status` do not carry it, and
it is not a session entry's `port`, which is the session's terminal.

```json
"ports": [{"port": 3000, "address": "127.0.0.1", "pid": 4123, "command": "node server.js"}]
```

At most 20 entries, lowest port first; one port can appear once per `address`. `command` has recognised secrets
removed, best effort, and is cut at 200 characters. `[]` means the session listens on nothing. `null` means unknown:
a macOS host or target, a helper that predates the field, or an unreachable session.

To show a port to the user, turn it into a URL. `environment` on the node says where the session runs:

1. **Session on the gateway** (`environment` is `local`): the URL is `http://127.0.0.1:<port>` on the gateway's
   loopback, or `http://[::1]:<port>` when `address` is `::1`.
2. **Session on a remote target:** `POST /api/sessions/{name}/forward` with `{"port"}` answers the URL, again on the
   gateway's loopback. The forward reaches `127.0.0.1` on the target, so a server bound only to `::1` or to another
   loopback address cannot be forwarded. One connection through it lasts at most 5 minutes.

Then either open the URL in the gateway's own Chrome, with `POST /api/sessions/{name}/open` and
`{"url", "target": "remote"}` (what `devbox-open --target remote` does; needs the `browser` feature, and the screen
is under `/browser/`), or in the user's browser. The user's browser reaches the gateway's loopback only when it runs
on the gateway host. From another machine, use a [preview](#previews).

### Previews

A preview proxies one of a session's ports on a gateway port of its own, taken from `general.preview_ports`
(`DEVBOX_PREVIEW_PORTS`). A port of its own is a separate origin, so the previewed pages can't use the dashboard's
login.

| Route | Answer |
|---|---|
| `GET /api/sessions/{name}/ports` | `{"previews": {"enabled", "reason"}, "chrome", "ports"}`. `ports` is `null` when unknown, else `[{"port", "address", "command", "scope": "loopback"\|"all", "preview": {"path"} or {"reason"}}]`. `chrome` says whether the gateway has its own Chrome |
| `POST /api/sessions/{name}/ports/{port}/open` | opens the port in the gateway's own Chrome and answers as `.../open` |
| `GET /preview/{name}/{port}` | the stable link: `302` to the preview port that shows it now. `404` when the session does not listen on the port, `503` with the reason when previews are off or every preview port is in use |

Every request to a preview port needs the access token, as the login cookie (browsers send it to every port of the
host) or a bearer. It must be same-origin, and is `404` once the session is gone or stops listening. The devbox
cookie and token are removed before forwarding, `Clear-Site-Data` and a devbox `Set-Cookie` are dropped from answers, and `Host` and `Origin` are rewritten to the previewed server's own
address. HTTP, streamed responses and websockets are relayed.

Limits:

- Previews need the `token` auth mode, and are plain HTTP: they are off on a dashboard served over HTTPS.
- The preview ports must reach the browser. A container has to publish them, and an SSH tunnel has to forward them.
- Previewed apps share the host's cookies with one another, and a preview port reused for another server shares
  browser storage with the earlier one.
- A remote session's connections through the forward last at most 5 minutes.

## Terminal websocket

`/s/{uid}/ws`, where `uid` is the session entry's `uid` (the `terminal-uid` feature). It takes the same
authentication and `Origin` rule as the API. A session that is not connected is 503.

A `uid` belongs to one session for as long as it lives, also across gateway restarts, so an address never reaches
another session. An address whose session has ended, and the `/s/{slot}/ws` address of older gateways, open the
websocket, send the output `This session has ended or was replaced.` and close with code 1000. Don't reconnect after
that: read the session list again. An HTTP request at such an address is 410.

The gateway relays to [ttyd](https://github.com/tsl0922/ttyd), at the commit pinned as `TTYD_COMMIT` in the
`Dockerfile`, so the protocol is ttyd's:

1. Open the websocket with subprotocol `tty`.
2. Send one binary message of JSON: `{"columns": 120, "rows": 40}`. Devbox sets no ttyd credential, so `AuthToken` is
   not needed. The terminal starts after this.
3. Every message after that is binary, and its first byte is the command.

| Client sends | |
|---|---|
| `0` + bytes | keyboard input |
| `1` + `{"columns", "rows"}` | resize |
| `2` | pause output |
| `3` | resume output |

| Server sends | |
|---|---|
| `0` + bytes | terminal output (not necessarily whole UTF-8 characters) |
| `1` + text | window title |
| `2` + JSON | ttyd client options |

- The gateway pings every 20 seconds and drops a client that does not answer, so a sleeping device stops holding the
  session at its terminal size.
- A message is at most 16 MiB.
- The relay does not forward ttyd's close code. Reconnect on any close you did not ask for, and send the size again.
  The exception is the ended session above.
- Hold the [typing lease](#typing-lease) while the user types.
- With the `terminal-viewers` feature, add `?viewer=ID` to say whose terminal it is (next section). The gateway does
  not pass it to ttyd.
- With the `view-only-terminals` feature, the gateway can make an idle terminal [view-only](#view-only-terminals).

## Terminal viewers

With the `terminal-viewers` feature, a terminal the user is not looking at can stay connected while nobody else looks
at that session. Zellij sizes a session to its smallest client, so the gateway closes a hidden terminal as soon as
another viewer shows the session. Without the feature, close a hidden terminal yourself.

`GET /api/viewers?viewer=ID` (**dashboard**) is a websocket, one per page or window. `ID` is 8 to 64 letters, digits,
`_` or `-` that the client picks at random and keeps while the page lives, also when it reconnects. A bad `ID` is 400.
More than 128 open viewers is 503. A newer socket with the same `ID` replaces the older one.

The client sends its full state when the socket opens and on every change:

```json
{"terminals": {"billing-api": true, "billing-ui": false}}
```

List every session whose terminal the client has open or wants open, at most 16. `true` means the user can see that
terminal now: the window is visible and the terminal is on screen. A malformed report closes the socket with code 1008.
Sessions the gateway does not know are ignored.

The gateway answers the first report, and then sends every change:

```json
{"terminals": {"billing-api": "free", "billing-ui": "shown"}, "closed": ["billing-ui"]}
```

| State | Other viewers | A hidden client |
|---|---|---|
| `shown` | one shows it now | has been disconnected; does not connect |
| `recent` | none now, but one did in the last 5 minutes | keeps a connected terminal; does not connect a new one |
| `free` | none in the last 5 minutes | may connect in the background |

- `closed` lists the client's terminals that the gateway closed since the last message, with websocket code 1000. If the
  client shows one by now, it connects it again.
- Report `true` before connecting a terminal the user just opened. One that is still reported hidden, while another
  viewer shows the session, waits up to 5 seconds for the report and is then closed.
- Only showing counts. A hidden viewer never disconnects another, and connecting in the background is not showing.
- A viewer whose socket drops keeps its last report for 30 seconds. After that its hidden terminals are closed, and what
  it still has connected counts as showing. A terminal whose viewer never reports counts as showing after 10 seconds.
- A terminal opened without `viewer` counts as showing while it is connected, and is never closed for another viewer.
- The gateway sees only terminals that connect through it, not a direct `zellij attach`.

### View-only terminals

With the `view-only-terminals` feature, a terminal that is shown but not used stops setting the session's size. It goes
view-only once it had no key, click, tap or scroll for 5 minutes, if another viewer shows the session and used it more
recently. Moving the mouse is not use. The terminal used last stays normal, so a session's only viewer never switches.
The session's target needs Zellij 0.44 or later; on an older one nothing switches.

The websocket stays open. The gateway shows the terminal through `zellij watch` instead, which has live output at the
session's size, and goes back to the normal client on the next use. It says so inside the output (`0`), with private
escape sequences that a terminal ignores when it doesn't know them:

| Server sends in the output | |
|---|---|
| `ESC ]7075;view-only;COLS;ROWS BEL` | view-only from now on, or the session changed size. Draw a grid of exactly that size, scaled to fit |
| `ESC ]7075;live BEL` | normal from now on, also sent when a connection starts. Fit the grid to the page and send the size |

| Client sends as input (`0`), each as a message of its own | |
|---|---|
| `ESC ]7075;ready BEL` | the grid has the size of the last sequence. The gateway draws the screen after this, or after 1 second |
| `ESC ]7075;wake BEL` | the user tapped or scrolled the view-only terminal |

- Any key wakes a view-only terminal. Send it as usual: the gateway holds what is typed, up to 64 KiB, and passes it on
  in order when the normal client is there.
- A click or scroll that arrives as a mouse report wakes it too, and is not passed on.
- The gateway ignores `1` (resize) while the terminal is view-only.
- A view-only terminal is redrawn at most once a second, with the screen as it is then; `zellij watch` sends the whole
  screen for every change. The first change after a quiet second comes at once, and waking does not wait. A resize
  passes what was held, and draws at once. A target whose devbox helper is from before this sends every change.
- Close code 1012 means that the terminal could not go back to normal. Connect again.

## Other routes

The desktop app does not need these; `server.py` has the details.

| Route | |
|---|---|
| `GET /api/widgets` | names of the dashboard's widget scripts |
| `GET /api/history` | ended sessions (`range`, `q`, `epic`) |
| `GET /api/stats` | usage, cost and reliability numbers |
| `GET /api/telemetry/preview` | the next telemetry push body |
| `GET /api/telemetry/export` | every kept rollup row, as a download |
| `GET /api/telemetry/consent` | whether telemetry is sent |
| `POST /api/telemetry/consent` | the user's choice to send |
| `POST /api/telemetry/ui` | dashboard feature counts |
| `GET /api/telemetry/pairing` | the collector pairing |
| `POST /api/telemetry/pair` | pair with a collector |
| `POST /api/telemetry/unpair` | forget the collector |
| `POST /api/stats/push` | a collector receiving another gateway's rows (push token) |
| `GET /api/stats/export` | rows as flat records (export token) |
| `POST /api/stats/export-token` | create the export token |
| `POST /api/stats/export-token/revoke` | revoke it |
| `GET /api/stats/collector` | collector state |
| `PATCH /api/stats/collector` | collector controls |
| `POST /api/stats/installs` | add an install and its push token |
| `POST /api/stats/installs/{name}/revoke` | revoke an install's token |
| `DELETE /api/stats/installs/{name}` | delete an install's rows |
| `POST /api/environments/{name}/bootstrap` | install or update the helper on a target |
| `POST /api/environments/{name}/test` | reach a target and check its helper |
| `GET /api/environments/{name}/doctor` | `devbox doctor` as the target sees it |
| `PUT /api/environments/{name}` | add or replace an environment |
| `DELETE /api/environments/{name}` | remove an environment |
| `GET /api/harnesses` | agent choices and their controls for an environment (`environment`) |
| `GET /api/providers` | model providers |
| `GET /api/providers/{id}/models` | a provider's models |
| `GET /api/providers/{id}/spend` | what a provider's key has spent of its spending limit |
| `PUT /api/providers/{id}` | add or replace a provider |
| `POST /api/providers/{id}/move-key` | move a provider's key from the user's OpenBao or Vault path to devbox's own |
| `DELETE /api/providers/{id}` | remove a provider |
| `GET /api/doctor` | the gateway's `devbox doctor` |
| `GET /api/settings` | gateway settings and their sources |
| `PATCH /api/settings` | change settings |
| `GET /api/settings/about` | version, auth mode and install details |
| `POST /api/settings/restart` | restart the gateway |
| `POST /api/settings/rotate-token` | a new access token |
| `GET /api/updates` | this release and the newest |
| `POST /api/updates/apply` | update now |
| `GET /api/dotfiles` | whether the [dotfiles checkout](guide/dotfiles.md) is up to date, and the last sync; `?refresh=1` fetches first |
| `POST /api/dotfiles/sync` | dashboard only: fast-forward the checkout and run its installer; 202, then follow the `GET`. The body's `path` is the checkout shown; 409 if it changed or a job is running |
| `POST /api/dotfiles/install` | dashboard only: run the installer without a pull; same body and answers |
| `POST /api/report` | a redacted problem report |
| `GET /api/bao` | OpenBao login state |
| `POST /api/bao/login` | start an OpenBao login |
| `GET /api/github` | GitHub login state |
| `POST /api/github/login` | start a GitHub device login |
| `POST /api/github/logout` | log GitHub out, and every environment that received the login |
| `POST /api/github/push` | copy the GitHub login to the default target, or to the `environment` in the body |
| `POST /api/github/forget` | stop warning that an old `target` of `environment` may hold the login |
