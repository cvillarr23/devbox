---
name: devbox-todo
description: Keep your plan and progress as a checklist in the session's Agent todo sidebar widget, so the user and your PM see "3/7" without reading the terminal. Use at the start of multi-step work to write the plan, as each step starts, finishes or gets stuck, and at the end of the session to close it out.
---

# Your plan and progress

Each devbox session has an **Agent todo** widget in its sidebar, folded by default. Its header
shows done of total, in red while a step is blocked, and the session's card and tree row show
the same count and the blockers. The user can tick steps there too.

Rule of thumb: **Needs me** holds what the user must do, your **todo** holds what you will do,
and the **journal** holds what happened.

```bash
devbox todo add "Write the store"            # a pending step
devbox todo add "Wire the CLI" --start       # begin it now; the step in progress goes back to pending
devbox todo start t2                         # the one step in progress (t2, or its position in the list)
devbox todo done t2
devbox todo block t3 --reason "needs the API key"
devbox todo list                             # "2/5 done" and each step's id and state (--json for scripts)
devbox todo complete                         # the plan is finished: every pending and in-progress step done
```

The MCP tools `todo_add`, `todo_start`, `todo_done`, `todo_block`, `todo_list` and `todo_complete`
do the same.

The status hooks mirror Claude Code's TodoWrite list and Codex's update_plan into this widget,
so you need not write the plan twice. A step takes the plan's state only when the plan moves it:
a tick, a `block` or a `devbox todo` write since then stays. Steps you add with `devbox todo add`
are never removed or reworded by the mirror; when your plan starts a step, the one in progress
goes back to pending.

Rules:
- Write the plan before you start multi-step work: one step per line, in the order you will do
  them. Skip it for a one-step task.
- Keep one step in progress. `start` moves the previous one back to pending, so mark a step done
  first.
- Mark a step done as soon as it is, not in a batch at the end.
- When you are stuck, `block` the step with a `--reason`. A blocked step turns the badge red for
  your PM. Ask the user with `devbox needs add` if the unblock is theirs, or your PM with
  `devbox msg send parent --kind blocker`. `start` it again once it is clear.
- At the end, run `devbox todo complete` before your final report. It leaves blocked steps
  blocked, since a blocker is not finished work, and prints what stayed open.
- If a write fails with "changed meanwhile", the user ticked a step after you read the list. Run
  `devbox todo list` and retry.
