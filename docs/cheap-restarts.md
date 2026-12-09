# Cheap restarts: hand-off, then `/clear`

A long-running session, a PM especially, that sits idle loses its prompt cache. The next
reply then re-reads the whole conversation at full price. Resuming a cold context is the
expensive way to continue.

Instead:

1. Ask the agent for a hand-off ("hand off", "write a hand-off", "wrap up for the night").
   The `devbox-handoff` skill has it append a `## Hand-off YYYY-MM-DD HH:MM` section to the
   session's notes: what was done, PRs and issues with their state, children and their
   state, open questions and next steps. It appends only, so your own notes are untouched
   and older hand-offs stay. devbox makes no model call; the agent writes the text.
2. Run `/clear` in the agent.
3. Tell it: "read your notes' latest hand-off and continue".

The same hand-off is worth writing before a finished session is killed.

## Turning it off

Set the session's meta `handoff` to `off` (`PATCH /api/sessions/<name>/meta` with
`{"handoff": "off"}`). The skill then does nothing for that session. The default is `on`.
`devbox-notes handoff` prints the current value.
