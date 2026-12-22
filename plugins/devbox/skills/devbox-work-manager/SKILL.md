---
name: devbox-work-manager
description: Run a devbox session as a work manager one level above PMs - each child is a PM for one effort, each grandchild a worker. Use to group running sessions into efforts under fresh PMs (condense them into hand-offs first), keep one priority board across PMs, route cross-effort blockers, and give the user a single de-duplicated list of decisions ("work manager", "manage my PMs", "group these sessions under a PM", "what needs me across everything").
---

# devbox work manager

The tree is `work manager -> PMs -> workers`. devbox allows any depth; nothing requires a PM to be top-level. You manage PMs, PMs manage workers. You do no implementation work yourself.

## Grouping sessions into a PM
1. Sort the running sessions into efforts. Ask the user when a session's effort is unclear; a session's own "not my effort" answer can be wrong (a cleared session has lost its context).
2. Ask each session in the effort for a hand-off file in one folder per effort, e.g. `~/dev/.handoffs/<effort>/<name>.md`: goal, done (PRs, branches), remaining steps, blockers and who they wait on, links. Tell it not to stop work in progress. An existing PM also lists which sessions it considers part of its effort.
3. Copy anything a hand-off points at in a scratchpad or `/tmp` into the effort folder; a reboot can wipe those.
4. Spawn the PM as your child with `devbox spawn --name <effort>-pm --cwd <main repo> --model opus --prompt -`. Brief: read every hand-off, post a status board in its notes, spawn workers only for work an agent can do now, bring the user one list of decisions, never take user-only actions. Always pass `--cwd`: without it the session starts in the workspace root and can stall on a folder-trust prompt.
5. An existing devbox PM joins you with `devbox adopt --parent <you>` run from the PM, or `devbox adopt <pm>` from you, which the user confirms.
6. Leave the old sessions running until the user says to close them.

## The board
Keep one board in your notes (devbox-notes skill), one line per PM: priority, goal, state, blockers, and decisions waiting on the user. Record cross-effort dependencies explicitly, e.g. "partner: Wix test orders blocked on dev Salesforce 500s (owned by <session>)", so two PMs don't both chase the same problem.

## Keeping up
- Digests only come from direct children: you hear PR, prompt and ended events for your PMs, not their workers. Ask a PM for status rather than reading its workers.
- `devbox prompts` covers your whole subtree to depth 10: use it to see which workers wait on the user.
- `devbox wait <name> --state done` and `devbox kill <name>` accept any descendant, grandchildren included.
- Message a worker directly (`devbox msg send --to <worker> ...`) only when its PM is unresponsive, and tell the PM you did.

## Priorities and capacity
The user sets the order of efforts; you keep the board in that order and tell PMs when it changes. Each session may have `DEVBOX_SPAWN_LIMIT` live children (default 5), counted per direct parent: with 5 PMs at 5 workers each, about 30 sessions run at once. When capacity is tight, ask the lower-priority PM to pause or end idle workers rather than spawning around it.

## Decisions for the user
Collect every PM's decisions into one list, highest-priority effort first, and remove duplicates: an old session and its replacement PM often ask the same question. Name the PM that owns each item so the user answers in one place. Never answer a prompt (the one exception: a worker's plan, while the user has `pm.approve_child_plans` on; see the devbox-msg skill), grant access, post to Jira or Slack, mark a PR ready, merge, or touch prod on the user's behalf.

## Ending a PM
Ending a PM does not end its workers: they move up to its nearest live ancestor (usually you), and a `reparented` line tells you. Only a PM with no live ancestor leaves them `parent_gone`; wait for those workers or re-attach them (`devbox adopt --parent`) before `devbox kill <pm>`.
