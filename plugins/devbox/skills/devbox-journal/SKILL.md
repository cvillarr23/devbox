---
name: devbox-journal
description: Record what happened in a devbox session as typed, timestamped journal entries (a fix, a decision and why, a command worth rerunning, a link, a release, and your own plan, progress, blockers and questions) instead of paragraphs in the notes; read a session's or a subtree's journal. Use when you fix something, decide something, cut or verify a release, hit a blocker, start or finish a step your PM follows, or the user asks what a session did.
---

# The session journal

Each devbox session has a **Journal** in its sidebar: timestamped, typed entries the user and your
PM scan and filter instead of reading notes paragraphs. A PM sees its subtree's outcomes in it
(decisions, PRs, releases, fixes, blockers and hand-offs) without asking each worker.

Rule of thumb: **Needs me** holds what the user must do, your **todo** holds what you will do,
the **journal** holds what happened, and the **status block** (`devbox handoff`) holds where the
work stands now.

```bash
devbox journal add --type fix "Item-level PATCH so ticks never lose to an add" --problem "Ticks raced the agent's add" --pr 412
devbox journal add --type decision "Journal edits are append-only records" --why "one writer per line, no rewrite races"
devbox journal add --type command --command "node --test app/tests/*.test.cjs" --output - < out.txt
devbox journal add --type link "Spike design" --link https://claude.ai/artifact/...
devbox journal add --type release "v0.6.0 is live in production" --link https://github.com/o/r/releases/tag/v0.6.0
devbox journal add --type progress "Store and CLI done; starting the widget"
devbox journal add --type blocker "Remote relay has no widget op yet"
devbox journal list                          # yours, oldest first (--json for scripts)
devbox journal list --type agent --since 2h  # the agent log: plan, progress, blocker, question, handoff
devbox journal list --scope curated          # PM: yours plus your subtree's outcomes, named SESSION/ID
devbox journal list --author user            # what the user wrote (agent, user, auto or a session name)
```

The MCP tools `journal_add` and `journal_list` do the same.

Types:
- `fix`: the fix in the text, the problem in `--problem`, and its `--pr` or `--link`.
- `decision`: what was decided in the text and why in `--why`.
- `command`: the command in `--command` (shown with a copy button) and a short output snippet in `--output`.
- `link`, `note`, `release`: as named. Write a `release` when you verify a rollout.
- `plan`, `progress`, `blocker`, `question`: your agent log, which your PM follows. One entry per
  step, not per tool call. A `question` here is a record; still ask your PM with `devbox msg send
  parent --kind question`.
- `pr`: devbox adds one entry per PR your session opens and keeps its state badge live through
  merge; you don't need to. Adding your own `pr` entry with `--pr` is fine, and devbox updates it.
- `handoff`: written by `devbox handoff write` (the devbox-handoff skill).

Rules:
- Write an entry when the thing happens, in one or two lines of Markdown. Put URLs in `--link`,
  PRs in `--pr` (a bare number means this checkout's repository) and commands in `--command`.
- Don't put user-only actions here: they go on Needs me (`devbox needs add`).
- Don't write secrets or tokens into entries.
- Older sessions kept an `## Agent log` section in their notes. Write new progress to the journal;
  leave the old section where it is.

## Importing old notes

To turn a session's `notes.md` hand-offs into journal entries and Needs-me items (the notes stay as
they are), you classify and the user reviews. `--session NAME` (yours, or a descendant's, so a PM can
import a child's) reads NAME's notes and writes into NAME's journal and Needs me:

```bash
devbox journal import --session NAME                       # the notes as sections: date, PRs, URLs, commands, and the schema
devbox journal import --session NAME --proposal p.json     # review: what would be written, and what it leaves uncovered
devbox journal import --session NAME --proposal p.json --apply   # write, after the user said yes
```

The MCP tool `journal_import` does the same.

- Write `p.json` as `{"entries": [...], "needs": [...], "skip": [...]}`: a `decision` for every decision
  (`why` says why), a `fix`, `pr`, `release`, `command` or `link` for each of those, and a Needs-me item
  for every open ask only the user can do. Give each its `section` title so it gets that hand-off's date.
- Cover every PR in the notes: `--apply` refuses while a PR is in no item; put one you leave out under
  `skip` with a reason. URLs, commands and untouched sections are listed as advice.
- Show the user the review and wait. Never pass `--apply` without their yes. Re-running skips what was imported.
