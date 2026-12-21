---
name: devbox-needs
description: Put things only the user can do, check or decide (approve a plan, run a command on their Mac, check a page at phone width, put a key in OpenBao, choose between options) on the user's Needs-me list in devbox, and read back what they ticked. Use whenever your work waits on a user-only action, instead of burying the ask in chat, notes or a PR body; also when a child session's ask is done, or the user asks what needs them.
---

# The user's Needs-me list

Each devbox session has a **Needs me** list in its sidebar. A PM, and the root of any session
tree, shows its whole subtree's list as one panel, and the phone's Needs-me tab adds it to the
pending prompts. The user ticks items off there. When they do, the agent that added the item
gets a devbox message of kind `update`.

Rule of thumb: **Needs me** holds what the user must do, your **todo** holds what you will do,
and the **journal** holds what happened.

```bash
devbox needs add "Approve the store layout in the PR description" --kind decide --link https://github.com/o/r/pull/12
devbox needs add "Run the installer on the Mac" --command "scripts/install-macos.sh"
devbox needs add "Put the ESPN key in OpenBao at fantasy/espn" --key bao:fantasy/espn-key
devbox needs list                      # your open items (--all adds done and dismissed, --json for scripts)
devbox needs list --scope subtree      # yours and your descendants', named SESSION/ID
devbox needs done n3 --note "handled it myself"
devbox needs dismiss core-13/n2        # no longer needed
devbox needs merge core-13/n4 ui-22/n1 # two asks for one thing: one row, one tick closes both
```

The MCP tools `needs_add`, `needs_list` and `needs_done` do the same.

Rules:
- Add an item the moment you need the user, one action per item, in one line that says what to
  do. Put the URL in `--link` and a command in `--command` rather than in the text.
- `--kind`: `do` (the user acts), `check` (the user looks and confirms), `decide` (the user
  chooses; say the options and your recommendation in the text or the link).
- Give a `--key` to anything another session may also ask for, such as a secret path or a
  deploy: open items with the same key show as one row and one tick closes them all.
- Keep working on whatever the item doesn't block. When you get the `update` message, or before
  you rely on the action, confirm with `devbox needs list --all`.
- Close your own item with `devbox needs done ID` when it no longer needs the user (you found
  another way, or it was done some other way). A PM closes a child's item as `SESSION/ID`.
- Don't use it for questions to your PM: those go through `devbox msg send parent --kind question`.
- When your session is killed, its open items move to your nearest live ancestor, so nothing the
  user still has to do is lost.
