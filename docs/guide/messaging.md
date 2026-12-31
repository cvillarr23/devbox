# Messaging

## Message urgency

Which `devbox-msg` kinds interrupt the receiver is configurable. An urgent message blocks the receiver's stop (for Pi, its settle boundary asks it to continue) until it has seen the message, and an idle agent gets a typed pointer line. Other messages wait for the receiver's next prompt. Urgency is resolved when the message is delivered, and the first match wins:

1. The message flag: `devbox msg send ... --urgent` or `--quiet`.
2. The recipient session's setting, kept in its meta as `messages: {"nudge": [kinds], "quiet": [kinds]}`. Set it with `devbox msg config SESSION --nudge done,update --quiet github` (`--reset` clears it), or `PATCH /api/sessions/{name}/meta`. `quiet` beats `nudge`.
3. The user config file, `$DEVBOX_CONFIG` or `~/.config/devbox/config.toml`, read by the devbox server:

   ```toml
   [messages]
   nudge = ["question", "blocker", "contract", "review", "github", "done"]  # replaces the default set
   nudge_after = 30    # seconds an urgent message waits before the nudge
   batch_window = 10   # wait this long after the newest message so a burst gets one line
   waiting_after = 300 # seconds a child may wait on a prompt, with nobody typing in it, before the PM is woken
   wake_filter = true  # only decisions wake a PM at once; false restores the old digest and done urgency
   rollup_after = 180  # a finished child waits this long for others, so they wake the PM once
   rollup_max = 900    # but never longer than this after the first
   cold_hold = 1800    # what can wait is held this long for a PM whose prompt cache has expired
   ```

   A missing or invalid file means the defaults.

   The same file sets the spawn limit, re-read on change so no restart is needed; Settings › Agents edits it too (`spawn.limit`). `DEVBOX_SPAWN_LIMIT` wins when set; a value that is not a whole number of 0 or more is ignored:

   ```toml
   [spawn]
   limit = 10   # live children per parent; 0 = no limit
   ```

   A `local.toml` in the same directory (untracked, for this machine only) is read over it: a key set in both takes the `local.toml` value, and tables merge key by key. A missing or invalid `local.toml` changes nothing. This applies to every table of the user config, not only `[messages]`. Environment variables still win over both files.
4. The defaults: `question`, `blocker`, `contract`, `review` and `github` are urgent. `update` and `done` are not. devbox reports a child's PR to its PM itself (opened, ready, green, merged), so a child sends `done` only for work with no PR, and needs no `update` about its PR. A PM hears of finished children through its digest, which rolls them up into one wake ([What wakes the PM](pm-workspace.md#what-wakes-the-pm)). With `wake_filter = false`, a session which has spawned children (a PM) also nudges on `done`, as before.

Each injected message ends with a reply hint. Most kinds get ``(reply: devbox-msg send SENDER --kind ... '...')``. A `review` says to push the fixes (devbox reports the PR) and to reply with `--kind question` only to disagree, and a `contract` says no reply is needed unless it breaks the receiver's work (`--kind blocker`). A message from `user` has no hint.

A message gets one pointer line per pane per batch, never one per message. The line gives the count, the senders and the kinds (`1 devbox message from devbox-638 (done)`, `3 devbox messages from devbox-646, devbox-638 (question, done)`): up to 3 session names, then `+N more`. It never carries a message body, because typed text arrives as the user's own prompt. For Claude, Codex and Pi with their hooks or managed extension nothing follows: the agent's prompt hook or Pi extension injects the messages with the next prompt, so the line carries no command. A pane whose agent has no prompt injection, including a Pi known only from its process without the extension, gets `: run devbox-msg inbox --unread` after it. Which channels each harness has is in [Delivery](../reference/hooks.md#delivery). An idle PM wakes within `nudge_after` + `batch_window` of a child's `question` or `blocker`. On a managed target the server resolves each message's urgency and the target stores it, but `nudge_after` and `batch_window` use the defaults there. The server also copies the session's `meta.json` (parent link, title, message settings) to the target when it connects, when it spawns a child and after every change, so the target's own copy matches the server's. If typing a nudge fails (no focusable pane, `zellij` unavailable), the message is nudged again after 30 seconds.

## Read state

A message the `devbox-status` hook injects (SessionStart, UserPromptSubmit or a Stop block) is marked read in the same step, under the session lock `ack` uses, and only the messages it injected are marked. The managed Pi extension uses the same rule through its bridge: at session start or before a turn it injects unread messages, and at settle it holds only for urgent messages or the journal reminder. A message that arrives while the agent is mid-turn is unread until the next prompt or stop injects it. Stop and Pi settle inject only urgent messages, so quiet messages wait for the next prompt. Because the agent has already seen what the hook or extension gave it, devbox's skills and spawn prompt don't tell it to run `devbox-msg inbox`, `ack` or `who`; those commands stay for people and for harnesses without hooks.
