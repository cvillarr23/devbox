---
name: devbox-handoff
description: Write a devbox session's hand-off (a status block of goal, state and next steps, plus the journal and Needs-me records behind it) so the session can restart cold with /clear instead of resuming a stale, expensive context, and read it back after a resume. Use when the user asks to "hand off", "write a hand-off", "wrap up for the night" or to save state before a restart, when the Hand off button sends its prompt, after a /clear ("read your hand-off"), when a PM session is about to be killed by post-merge, or to hand the session and its children over to a new session ("hand off to a new session", devbox succeed).
---

# devbox hand-off

A session that sits idle loses its prompt cache, and the next reply re-reads the
whole conversation at full price. A hand-off lets the user `/clear` and restart
from a short summary instead. devbox makes no model call: you write it.

A hand-off is structured, not a notes paragraph:
- the **status block**: goal, state and next steps, replaced on each hand-off;
- **journal** entries for what happened (devbox-journal skill);
- **Needs-me** items for what the user must do (devbox-needs skill). They stay live; never copy them into text.

1. Check the per-session switch. If it prints `off`, stop and tell the user hand-off
   is disabled for this session. If the command fails, carry on.

   ```bash
   devbox-notes handoff
   ```

2. Gather facts instead of recalling them. Skip a source that is empty or fails.

   ```bash
   devbox handoff show          # the current status block, open Needs-me items, recent journal
   devbox events --limit 50     # this session's event log
   devbox prompts               # PM: children's pending prompts
   ```

   Check PR and issue state with `gh pr view` / `gh issue view` rather than from memory.
   A PM reads its children's outcomes with `devbox journal list --scope curated`.

3. Record what is missing before the summary:
   - each decision, fix or release not yet in the journal: `devbox journal add --type decision|fix|release ...`;
   - each thing only the user can do, check or decide: `devbox needs add ...`.

4. Write the status block. It replaces the previous one and adds one `handoff` journal entry.
   Keep each part short; Markdown is fine. For a PM, the state names each child and its state.
   Leave out secrets and tokens.

   ```bash
   devbox handoff write --goal "Ship the #370 journal" \
     --state "PR 1 (store, CLI, MCP) in review; widget half done" \
     --next "Finish the filter chips; answer Copilot on #412"
   ```

   The MCP tool `handoff_write` does the same.

5. Tell the user how to resume cheaply: run `/clear`, then say "read your hand-off and
   continue". The new context runs `devbox handoff show` first.

## Handing over to a new session

When the user asks to "hand off to a new session", or the **Hand off to a new session** prompt
arrives, write the hand-off as above (steps 1-4), then run:

```sh
devbox succeed                      # or the MCP tool session_succeed
devbox succeed --prompt-file successor-brief.md --model opus   # extra brief for the successor; its model
devbox succeed --provider plan      # the successor keeps this session's provider and model unless you name others; plan is the Claude plan
```

A successor starts beside this session with the hand-off as its first prompt, every child moves
to it, and this session ends once the successor has started (at most `--timeout`, 3 minutes by
default). Don't ask the children to `devbox adopt` and don't kill this session yourself.

Sessions from before the status block kept `## Hand-off` sections in their notes; after a
resume with no status block, read the newest of those with `devbox-notes cat`, or turn them
into records with `devbox journal import` (devbox-journal skill).

To turn this off for a session, set its meta `handoff` to `off`
(`PATCH /api/sessions/<name>/meta`).
