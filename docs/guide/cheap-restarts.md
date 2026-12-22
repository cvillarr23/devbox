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

## Turning it off

Set the session's meta `handoff` to `off` (`PATCH /api/sessions/<name>/meta` with
`{"handoff": "off"}`). The skill then does nothing for that session. The default is `on`.
`devbox-notes handoff` prints the current value.
