# Cheap restarts: hand-off, then `/clear`

A long-running session, a PM especially, that sits idle loses its prompt cache. The next
reply then re-reads the whole conversation at full price. Resuming a cold context is the
expensive way to continue.

Instead:

1. Ask the agent for a hand-off ("hand off", "write a hand-off", "wrap up for the night"),
   or press **Hand off**. The `devbox-handoff` skill has it record missing decisions and
   fixes in the journal and user-only actions on Needs me, then write the session's status
   block (`devbox handoff write`): the goal, where the work stands and the next steps. Each
   hand-off replaces the status block and adds one `handoff` journal entry, so older ones
   stay in the journal. Your notes are untouched. devbox makes no model call; the agent
   writes the text.
2. Run `/clear` in the agent.
3. Tell it: "read your hand-off and continue". It runs `devbox handoff show`.

The same hand-off is worth writing before a finished session is killed.

## Hand off to a new session

When a session's context is past saving, a PM's especially, hand it over to a fresh session
instead of clearing it: **Hand off to a new session…** in the session's ⋯ menu, or ask the agent
to run `devbox succeed` (MCP `session_succeed`) after its hand-off. In one step devbox:

- starts a successor beside it (the same parent, or the top level, and the same environment,
  directory and agent), named after it with the next `-N` unless `--name` says otherwise, with a
  hand-off document as its first prompt: the status block, each child's state, work item and PR,
  the open Needs-me items, any `--prompt-file` notes, and to check in on each child first;
- moves every live child to the successor. The children are not asked; each logs a `membership`
  event with `action=reparented` and `via=succession`;
- ends the old session once the successor's agent reports in, or after `--timeout` (3 minutes by
  default). Its open Needs-me items and unread messages go to the successor, and its record is
  archived like any ended session's;
- redirects what still names the old session: `devbox msg send --to OLD` reaches the successor,
  and the old dashboard page opens the successor's.

`devbox succeed` refuses to start until a hand-off exists; pass `--goal`, `--state` and `--next`
to write it in the same command. If the successor ends before it starts, the old session keeps
running and is told so.

## Turning it off

Set the session's meta `handoff` to `off` (`PATCH /api/sessions/<name>/meta` with
`{"handoff": "off"}`). The skill then does nothing for that session. The default is `on`.
`devbox-notes handoff` prints the current value.
