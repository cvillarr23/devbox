# Session widgets

## Session widget state

Sidebar widgets keep their records in one store, so the dashboard, agents and scripts read and write the same data. `app/devbox/widgets/widgets.py` declares each widget in `REGISTRY` with a shape, its fields and what happens to it when the session ends:

| Widget | Shape | Holds |
|---|---|---|
| `needs` | items | what only the user can do, check or decide: `text`, `kind` (do, check, decide), `state` (open, done, dismissed), `key`, `link`, `command`, `note`; `done_at` is set when it leaves `open` |
| `todo` | items | the agent's own plan: `text`, `state` (pending, in_progress, done, blocked), `note` (why it is blocked). Written with `devbox todo` or the `todo_*` MCP tools |
| `journal` | log | what happened: `type` (note, command, link, pr, fix, decision, release, handoff, plan, progress, blocker, question), `text`, `link`, `command`, `output`, `pr`, `state` (a PR's lifecycle), `problem`, `why`, `tags` |
| `status` | items | the hand-off status block: one item `status` with `goal` (up to 1000 characters), `state` and `next` (up to 3000 each) |
| `board` | items | a work manager's board: `kind` (effort, dep), `effort` and `uid` (the PM), and for a dep `on`, `on_uid` (the PM it waits on) and `note` |
| `notes` | text | the session's `notes.md`; `devbox-notes` and the Notes widget are unchanged |

An **items** widget is `sessions/<name>/widgets/<widget>.json`: a list of items, each with an `id`, a version `v`, `added_by`, `updated_by` (`{session, pane, uid}`, or `{session: "user"}` for the dashboard) and timestamps. A **log** widget is append-only `widgets/<widget>.jsonl`, rotated at 1 MiB like the event log; an edit or removal is appended as a record that names the entry, and reads fold it in. Every widget has a `rev` that moves on each write, so a poller can compare one number. For remote sessions the records live on the gateway, like notes; a remote agent reaches them through the relay.

A patch is a list of ops, applied all or none:

- `{op: add, fields, id?, before?}` (an omitted id is generated, such as `n7`)
- `{op: update, id, base_v?, fields}` and `{op: remove, id, base_v?}`
- `{op: move, id, before?}` (no `before` moves it to the end; a move does not change versions)
- notes take `{op: append, text}`

With `base_v`, an op fails with a conflict only when that same item changed or was removed meanwhile, so a tick in the dashboard and an agent adding an item at the same time both succeed. A whole-list replace (`PUT`, `devbox widget set`) takes `base_rev` and fails if anything changed.

HTTP (`/api/sessions/<name>/...`): `GET widgets` lists the widgets with their fields and revs; `GET widgets/<w>[?type=&limit=&scope=]` reads one; `PATCH widgets/<w>` takes `{ops}`; `PUT widgets/<w>` takes `{items, base_rev}` (or `{content, base_version}` for notes). A conflict is `409` with the current item (`{id, item}`) or document (`{rev, items}`). Dashboard writes are recorded as the user. On the control socket these routes are read-only: an agent writes with `devbox widget`, which checks the caller, and a `PUT` or `PATCH` there is `403`.

`type` takes one log type or several separated by commas. `scope=subtree` (`devbox widget get --subtree`) reads the session and every live descendant, ten levels down, as one list: each item carries `session` and `depth`, and `revs` holds each session's rev. A log's entries are merged oldest first and `limit` applies to the merged list. `notes` has no subtree view.

When someone other than an item's adder updates or removes a `needs` item, and the adder's session still runs (the same session, by its uid, not a later one with the same name), the adder's pane gets a devbox message of kind `update` from the writer (the user for a dashboard tick). One write sends each adder one message listing its items. A write that changes nothing sends none. The messages go out after the write returns, and one that cannot be delivered is logged.

When a session is killed, each widget's `on_end` runs just before its folder is archived. `needs` is `hand_up`: its open items move to the nearest live ancestor under new ids (even past the 500-item limit, so none is lost), each with `handed_from: {session, uid, id, at}`, and the ancestor's journal gets one `handoff` entry naming the archive folder. The other widgets are `archive`: their records stay in the archived folder.

The PM tree (`GET .../tree`, the tree stream) gives each node `needs_open`, `todo: {done, total}`, `blockers` (todo items in state `blocked`) and `widget_revs`. A sidebar widget gets `ctx.watchWidget(name, cb)`: one shared poll of `GET widgets` about every 1.5 seconds while the tab is visible calls `cb(rev)` with the current rev and on each change, and the returned function stops watching. The poll stops when nothing watches, and a widget's watches stop when it unmounts (see [Widgets](../design/ui.md#widgets)).

`devbox widget list|get|set|patch [WIDGET] [--session NAME]` and the MCP tools run as the detected session, over the control socket or the remote relay. `--session` names whose widget it is: an agent may use its own session's widgets and its descendants', and anything else is refused (`403`). Examples:

```sh
devbox widget patch needs --add --set text='Put the ESPN key in OpenBao' --set kind=do --set key=bao:fantasy/espn-key
devbox widget patch needs --update n3 --base-v 2 --set state=done --session ui-369
devbox widget get journal --type decision --limit 20
devbox widget get needs --subtree
echo '[{"op": "move", "id": "t4", "before": "t1"}]' | devbox widget patch todo -
```

### Needs me

`devbox needs` (and the MCP tools `needs_add`, `needs_list`, `needs_done`) is the user's to-do list over the `needs` widget; the devbox-needs skill tells agents when to use it. It runs as a few `widget` operations, so it works the same over the relay.

```sh
devbox needs add "Check the Needs-me tab at phone width" --kind check --link https://devbox.local/view/pm-ui
devbox needs add "Put the ESPN key in OpenBao" --key bao:fantasy/espn-key
devbox needs list [--scope subtree] [--all] [--json]
devbox needs done ID [--note TEXT]     # or dismiss
devbox needs merge ID ID... [--key KEY]
```

An item is named by its id (your own session's) or `SESSION/ID` (a descendant's; `list --scope subtree` prints them that way). Items that share a `key` are one thing to do: `done` or `dismiss` on one closes every open item with that key in the caller's subtree, and each adder gets its `update` message. `merge` gives items one key: the `--key` given, else one they already have, else `merge:SESSION/ID` of the first.

In the dashboard, **Needs me** is the first sidebar widget: the session's open items with checkboxes, a link that opens in a new tab and a copyable command; done items fold under "N done"; the user adds items, and with Edit changes, reorders (↑ ↓) or dismisses them. A tick sends only the new state, so it never conflicts with an agent's write; an edit names the item's version and reloads on a conflict. A session card shows "Needs me: N" for its own and its descendants' open items, and a PM's rail shows each child's count. The PM workspace's **Needs me** entry (and the phone tab of that name) shows the subtree's prompts, then its items: rows that share a key show as one (×N) and one tick closes them all, and **Merge…** gives two rows one key. The PM's default view is still its own terminal.

### Git

The **Git** widget shows the checkout where the session's most recently active agent is, else the session's working directory: the branch (or commit, when detached) with a copy button, how far it is ahead of or behind its upstream, changed, conflicted and untracked file counts, stashes, and the worktree list. For a github.com `origin` it links the repository, and the branch once `origin` has one of the same name. It fetches nothing, so ahead and behind are as of the last `git fetch`.

It starts folded, and git runs only while it is unfolded. The widget reads `GET /api/sessions/<name>/git` every 10 seconds; the gateway serves the same answer for 5 seconds, to every viewer. The commands only read (no index refresh, no `core.fsmonitor` hook) and share a 5-second limit. For a remote session the gateway runs the target helper's `git-status` command over its own connection, which needs a helper with that feature (`devbox env bootstrap`).

### Ports

The **Ports** widget lists the TCP ports the session's processes listen on, each marked **local only** (loopback) or **all interfaces**. A port on all interfaces is reachable from that machine's network without devbox's token. **Preview** opens the port in a new tab through the gateway, behind the access token, and **Open in devbox's Chrome** opens it in the gateway's own browser. Previews need `general.preview_ports` (see [previews](../api.md#previews), which also lists the limits). The list needs Linux where the session runs.

### Files

The **Files** widget uploads files, such as screenshots and logs, into the session: pick them, or drop them on the widget. On a phone, **Photo or camera** opens the photo library or the camera. A file may be up to 25 MiB. It is saved in the session's working directory as `.devbox-uploads/<session>/<name>`, on the remote target for a remote session. A name keeps only letters, digits, `.`, `_` and `-`, and gets a number when it is taken, so an upload never overwrites a file.

Nothing goes to the agent on its own. Each finished file has **Message agent**, which sends the session a message with the path, **Add to notes**, and a button that copies the path. The list lasts until the page is reloaded; the files stay until you delete them, or with the worktree they are in. The folder holds a `.gitignore`, so git neither shows nor commits it.

Files go one at a time and carry on while the widget is folded. After a failed connection, **Retry** goes on where the upload stopped. Leaving the page ends an upload, and a part left unfinished for a day is removed by the next upload to that session. A remote session needs a helper with the `upload` feature (`devbox env bootstrap`).

### Journal and hand-off

`devbox journal` (and the MCP tools `journal_add`, `journal_list`) writes and reads the session's `journal`; the devbox-journal skill tells agents which type to use. `devbox handoff` (and `handoff_write`, `handoff_show`) writes and reads the `status` block; the devbox-handoff skill and the **Hand off** button use it.

```sh
devbox journal add --type fix "Item-level PATCH" --problem "Ticks raced the add" --pr 412
devbox journal add --type decision "Append-only edits" --why "one writer per line"
devbox journal add --type command --command "node --test tests/web" --output - < out.txt
devbox journal list [--type A,B|agent] [--since 2h] [--author agent|user|auto|SESSION] [--scope session|curated|subtree] [--limit N] [--json]
devbox handoff write --goal TEXT --state TEXT --next TEXT    # - reads stdin
devbox handoff show [--json]
```

A bare `--pr N` names PR N in the current checkout's GitHub repository (`OWNER/REPO#N`). `--type agent` is the agent log: `plan`, `progress`, `blocker`, `question` and `handoff`. `--author` matches the entry's writer: `user` (the dashboard), `auto` (devbox itself) or `agent` (any session), or one session by name. `--scope curated` is what an ancestor sees by default: its own entries plus its descendants' `decision`, `pr`, `release`, `fix`, `blocker` and `handoff` entries, named `SESSION/ID`; `subtree` adds every descendant entry.

devbox keeps one `pr` entry per PR on the owning session's journal: on each pass the PR watcher adds it if it is missing and updates its `state` as the PR moves through review to `merged` or `closed`, writing only when something changed. Adding a `pr` entry for a PR the journal already has updates that entry instead, whichever writer came first, so each PR shows once; a `fix` or `decision` can still name the same PR. Raw PR events, which only a lifecycle change logs, stay in the event log.

`devbox handoff write` replaces the status block and adds one `handoff` journal entry with a snapshot of it and the number of open Needs-me items; it needs at least one of goal, state and next, and a field over its limit is refused before anything is written. `devbox handoff show` prints the status block, the open Needs-me items and the newest decision, fix, PR, release, blocker, question and hand-off entries: what a new context reads after `/clear`.

### Work-manager board

`devbox board` (and the MCP tools `board_show`, `board_order`, `board_dep`) is a work manager's board: its efforts (each child session but scratch shells, usually one PM per effort) in the user's priority order, generated from records. The devbox-work-manager skill tells agents how to use it.

```sh
devbox board show [--json]
devbox board order PM [PM...]                       # these first, in this order; the rest keep theirs
devbox board dep add PM --on OTHER [--note TEXT]    # PM waits on OTHER; adding it again replaces the note
devbox board dep rm PM --on OTHER
```

Each effort shows its PM's state, its Needs-me count (the open items and pending prompts of the PM and its whole subtree), its status block (`devbox handoff write`), its workers (two levels below the PM) with todo progress, blocked todos and PRs, and the efforts it waits on. A decision list follows: the whole subtree's open `decide` items and pending prompts (scratch shells left out, as `devbox needs` leaves them out), one group per effort in priority order and then "across efforts" (the work manager's own). Items that share a key are one row, under the highest-priority effort among them, and an open do or check item with a decision's key joins its row, so one tick closes them all as in Needs me.

Only the order and the dependencies are stored, in the work manager's `board` widget: one `effort` item per ordered PM (the list order is the priority order) and one `dep` item per dependency. Efforts not ordered yet follow the ordered ones, by name. Items name a PM by its uid as well as its name, so a later session that takes an ended PM's name does not inherit its place. An entry whose PM no live session holds any more shows as ended, and the next `order` or `dep` drops it; a PM that is live but briefly not a child (detached and re-adopted) keeps its entries. Reading the board takes no session lock, so it never recreates the folder of a PM that is being killed. Writes replace the list with the `base_rev` that was read, so a concurrent change refuses the write instead of losing it. `show` reads through the `board` operation, so it works the same over the relay.

In the dashboard, a work manager's PM workspace (a session with grandchildren, or whose board was ever written) gets a **Board** row at the top of the rail. It shows the same board, read through the `board` operation (`POST /api/sessions/<wm>/board`) and read again whenever the tree stream changes something on it. Efforts sit in columns, each with its PM's card, status block, workers and what it waits on, beside the decision list. **Move up** and **Move down** on an effort write the whole order as the user (`PUT …/widgets/board` with `base_rev`; a concurrent change is a 409, and the board reloads). Ticking a decision closes it like a tick in Needs me, and every adder is told. Clicking a worker, a PM or a prompt opens that session. Dependencies show as **Waits on** lines and are edited from the CLI or MCP. On a phone, Board takes the Children tab's place: efforts stack, each PM's workers fold into one line, and a **Board | Decide** switch shows the efforts or the decisions.

Devbox registers the server as `devbox` in the user's `~/.claude.json` (`mcpServers`) and `~/.codex/config.toml` (`[mcp_servers.devbox]`), at home setup and on remote bootstrap. Other servers are never touched, and an existing `devbox` entry is kept. Managed MCP config is not used, because Claude treats it as the only MCP source.

Worktrees made by `devbox spawn --worktree` inherit Claude's folder trust: when the repo is already trusted in `~/.claude.json` (`projects[<path>].hasTrustDialogAccepted`), the new worktree is marked trusted so the child skips the trust dialog. Untrusted repos still prompt, and a missing, unparsable or symlinked `~/.claude.json` is left alone.

