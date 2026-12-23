---
name: devbox-notes
description: Read the current devbox session's notepad (the Notes widget in the devbox web UI sidebar), or write to it when the user explicitly asks you to note something there, with automatic session detection or an explicit --session. Use when the user asks to note, jot down, add something to the notes/notepad/session notes, or asks what's in them. Not for your own progress, decisions or hand-offs.
---

# devbox session notes

Each devbox zellij session has a markdown notepad. The user sees it live in the
session sidebar, and edits it there too. It is the user's scratchpad, not yours:
write to it only when the user asks you to note something there.

Where your own output goes instead:

| What | Where |
|---|---|
| Something only the user can do, check or decide | `devbox needs add` (`--key` for an ask several sessions share); the devbox-needs skill |
| A fix, decision, command, release, plan, progress or blocker | `devbox journal add`; the devbox-journal skill |
| Where the work stands, for the next context | `devbox handoff write`; the devbox-handoff skill |

The CLI detects the current session from the attached Claude pane, the relay's
`DEVBOX_SESSION`, the Zellij environment, or an exact agent thread registration
whose process is still alive. It fails if detection is missing or ambiguous; it
never guesses from a working directory. `devbox-session` prints the session name;
`--json` includes pane and detection source.

```bash
devbox-session                     # print the current session name
devbox-session --json              # include pane and detection source
devbox-notes cat                     # read the notes
devbox-notes append "- [ ] retry the migration after the backfill"   # only when the user asked
devbox-notes write < new-notes.md    # replace everything (read first!)
devbox-notes --session other cat     # another session's notes
```

Rules:
- Append nothing the user didn't ask for. Notes from older sessions stay readable with `cat`.
- Prefer `append`. The user may be typing in the widget at the same time, and
  `append` never removes their text.
- Run `write` only after `cat`, when the user asked you to reorganize or
  rewrite the notes. Preserve anything you weren't asked to change.
- Keep entries short and scannable: bullets, `- [ ]` checkboxes, `##` headings.
- Don't write secrets or tokens into notes.
- Try automatic detection before asking the user for a session name. If it fails,
  report the error and ask which session they mean, then use `--session`. Don't guess.

On managed remote environments, notes are relayed to devbox over the control connection. The path command is available only inside the local devbox container.
