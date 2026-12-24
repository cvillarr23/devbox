---
name: devbox-work-manager
description: Run a devbox session as a work manager one level above PMs - each child is a PM for one effort, each grandchild a worker. Use to group running sessions into efforts under fresh PMs (condense them into hand-offs first), keep one priority board across PMs, route cross-effort blockers, and give the user a single de-duplicated list of decisions ("work manager", "manage my PMs", "group these sessions under a PM", "what needs me across everything").
---

# devbox work manager

The tree is `work manager -> PMs -> workers`. devbox allows any depth; nothing requires a PM to be top-level. You manage PMs, PMs manage workers. You do no implementation work yourself.

## Grouping sessions into a PM
1. Sort the running sessions into efforts. Ask the user when a session's effort is unclear; a session's own "not my effort" answer can be wrong (a cleared session has lost its context).
2. Ask each session in the effort to run `devbox handoff write` (goal, state, next steps, blockers and who they wait on), with its PRs and branches on the session. The block is in that session's own record, so read it with the board (`devbox board show`) or ask the session. Put anything only the user can do on its Needs-me list. Tell it not to stop work in progress. An existing PM also lists which sessions it considers part of its effort. For a session that can't run the command, fall back to a hand-off file in one folder per effort, e.g. `~/dev/.handoffs/<effort>/<name>.md`.
3. Copy anything a hand-off points at in a scratchpad or `/tmp` into the effort folder; a reboot can wipe those.
4. Spawn the PM as your child with `devbox spawn --name <effort>-pm --cwd <main repo> --model opus --prompt -`. Brief: read every hand-off, write its status block (`devbox handoff write`), spawn workers only for work an agent can do now, bring the user one list of decisions, never take user-only actions. Always pass `--cwd`: without it the session starts in the workspace root and can stall on a folder-trust prompt.
5. An existing devbox PM joins you with `devbox adopt --parent <you>` run from the PM, or `devbox adopt <pm>` from you, which the user confirms.
6. Leave the old sessions running until the user says to close them.

## The board
`devbox board show` (MCP `board_show`) prints your board, generated from records: your PMs in the user's priority order, each with its status block (the PM's `devbox handoff write`), its Needs-me count, its workers' todo progress, PRs and blockers, and what it waits on, then one decision list (the subtree's open `decide` items and pending prompts, highest-priority effort first, with shared keys as one row). The user sees the same board in your dashboard workspace. Don't keep a board in your notes.

You keep only two things on it:
- **The order.** `devbox board order <pm> [<pm>...]` (MCP `board_order`) puts those PMs first, in that order. Set it when the user tells you the priorities, and tell the PMs when it changes. The user can also reorder it from the dashboard.
- **Cross-effort dependencies.** `devbox board dep add <pm> --on <other-pm> --note "Wix test orders wait on dev Salesforce 500s"` (MCP `board_dep`), and `devbox board dep rm <pm> --on <other-pm>` when the dependency is resolved. Recording them stops two PMs from chasing the same problem.

Ask PMs to keep their status block current with `devbox handoff write`, and to give a shared ask (a secret, a deploy) a Needs-me `--key`, so the decision list shows it once.

## Keeping up
- Digests only come from direct children: you hear PR, prompt and ended events for your PMs, not their workers. Ask a PM for status rather than reading its workers.
- `devbox prompts` covers your whole subtree to depth 10: use it to see which workers wait on the user.
- `devbox watch child <name> --until finished|asks|ended`, `devbox wait <name> --state done` and `devbox kill <name>` accept any descendant, grandchildren included. Prefer the watch, then end your turn: it sends one message, so nothing holds your turn open.
- Message a worker directly (`devbox msg send --to <worker> ...`) only when its PM is unresponsive, and tell the PM you did.

## Priorities and capacity
The user sets the order of efforts; you keep the board in that order and tell PMs when it changes. Each session may have `DEVBOX_SPAWN_LIMIT` live children (default 5), counted per direct parent: with 5 PMs at 5 workers each, about 30 sessions run at once. When capacity is tight, ask the lower-priority PM to pause or end idle workers rather than spawning around it.

## Decisions for the user
The board's decision list (`devbox board show`, or `devbox needs list --scope subtree` for every kind) is the one list for the user. When two items ask the same question (an old session and its replacement PM often do), merge them with `devbox needs merge` so they show and close as one. Never answer a prompt (the one exception: a worker's plan, while the user has `pm.approve_child_plans` on; see the devbox-msg skill), grant access, post to Jira or Slack, mark a PR ready, merge, or touch prod on the user's behalf.

## Ending a PM
To replace a PM whose context has grown costly, have it run `devbox succeed` after its hand-off, at a milestone such as a wave's PRs merged and their children ended, not mid-wave: a fresh PM starts under you, takes its workers and the old one ends. Ending a PM does not end its workers: they move up to its nearest live ancestor (usually you), and a `reparented` line tells you. Only a PM with no live ancestor leaves them `parent_gone`; wait for those workers or re-attach them (`devbox adopt --parent`) before `devbox kill <pm>`.
