---
name: devbox-handoff
description: Write a hand-off summary into the devbox session's notes so the session can restart cold with /clear instead of resuming a stale, expensive context. Use when the user asks to "hand off", "write a hand-off", "wrap up for the night" or to save state before a restart, or when a PM session is about to be killed by post-merge.
---

# devbox hand-off

A session that sits idle loses its prompt cache, and the next reply re-reads the
whole conversation at full price. A hand-off in the notes lets the user `/clear`
and restart from a short summary instead. devbox makes no model call: you write it.

1. Check the per-session switch. If it prints `off`, stop and tell the user hand-off
   is disabled for this session. If the command fails, carry on.

   ```bash
   devbox-notes handoff
   ```

2. Gather facts instead of recalling them. Skip a source that is empty or fails.

   ```bash
   devbox events --limit 50     # this session's event log
   devbox prompts               # PM: children's pending prompts
   devbox-msg inbox             # unread messages
   devbox-notes cat             # what the notes already say
   ```

   Check PR and issue state with `gh pr view` / `gh issue view` rather than from memory.

3. Write the hand-off: what was done; PRs and issues touched, each with its state;
   for a PM, each child and its state; open questions; next steps, concrete enough to
   act on cold. Keep it short and leave out secrets and tokens.

4. Append it under a dated heading. Never use `write`: it would replace the
   user's notes. Older hand-offs stay; the newest is the last one.

   ```bash
   { printf '## Hand-off %s\n' "$(date '+%Y-%m-%d %H:%M')"; cat <<'TEXT'
   - Done: ...
   - PRs/issues: #12 merged, #13 in review
   - Open questions: ...
   - Next: ...
   TEXT
   } | devbox-notes append -
   ```

5. Tell the user how to resume cheaply: run `/clear`, then say "read your notes'
   latest hand-off and continue".

To turn this off for a session, set its meta `handoff` to `off`
(`PATCH /api/sessions/<name>/meta`).
