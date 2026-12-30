---
name: devbox-spawn
description: Start a child devbox session with its own agent, prompt and optional git worktree, and collect its result. Use when the user asks to spawn, delegate, fan out or run work in parallel in another devbox session, or when a task splits into independent, well-specified pieces that a cheaper agent can do while you coordinate.
---

# devbox spawn

`devbox spawn` creates a session, optionally makes a git worktree from the current repo, starts an agent with your prompt, records you as its parent, and prints the child's name and URL.

```bash
devbox spawn --worktree feat/42-retry --agent claude --model sonnet \
  --permission-mode plan --prompt - <<'EOF2'
...the brief...
EOF2
devbox spawn --cwd /workspace/other --agent codex --prompt "run the migration dry-run"
devbox spawn --environment server --prompt "..." --json    # managed environment
```

Flags: `--name`, `--environment` (default: yours), `--cwd DIR` or `--worktree BRANCH` (not both; the worktree is a sibling of the repo you run it from and needs the same environment as you), `--agent claude|codex|pi`, `--provider ID|plan` (claude only: run Claude Code on a model provider from Settings, Providers; `plan` is the Claude plan; default: the environment's `default_provider`, else the plan), `--model` (claude: `opus|sonnet|haiku`, or on a provider any of its model ids, or `auto` for a low-cost one; codex: any model name; pi: any model in Pi's own catalog, such as `openrouter/anthropic/claude-sonnet-4`), `--effort LEVEL` (claude: `low|medium|high|xhigh|max`; codex: `minimal|low|medium|high|xhigh`; pi: `off|minimal|low|medium|high|xhigh|max`; unset keeps the CLI default; a restart resumes at the same effort), `--permission-mode plan|auto` (claude only; unset means `auto`), `--prompt TEXT|-`, `--workflow ticket|spike|pm|none` (the steps its attention shows on the dashboard; unset, devbox infers it: pm with children, ticket with an issue), `--auto-nudge` (message the child once per stall), `--auto-approve-plans` (answer its plan prompts for it), `--json`.

The parent link is taken from your detected session, never from an argument. Without a detected session the child is top-level. A parent can have a limited number of live children: `DEVBOX_SPAWN_LIMIT`, else `[spawn] limit` in `~/.config/devbox/config.toml` (default 5, `0` = unlimited); past that spawn refuses, so end or reuse a child first.

## Picking a model
Run `devbox models` once before you spawn. It answers with a pick when a provider with low-cost models is set up. Then take the first row that fits:

| Work | Flags |
|---|---|
| Security, secrets, logins, concurrency, releases, design, a change across repos, or a coordinator | `--model opus` |
| A bug whose cause isn't known, a change across several parts, or an unclear spec | `--model sonnet` |
| A bug with a known cause, tests, CRUD, a small feature that follows an existing pattern, docs, renames; `devbox models` has a pick | `--provider ID --model auto --permission-mode plan` |
| The same small work; `devbox models` has no pick | `--model sonnet` |

`ID` is the provider `devbox models` names. When the environment has a `default_provider`, add `--provider plan` to the `opus` and `sonnet` rows, or they run on that provider. Read a low-cost child's plan before it writes code. After one failed fix round, give the work to `--model sonnet`. The code goes to the provider and the model's host, so stay on the plan for a repo where the user doesn't want that.

## Picking an agent
- **claude** (default): coordinators and most workers. It follows a long brief and the parent protocol most reliably.
- **claude on a provider** (`--provider ID`): the same harness on a cheaper model, such as GLM or a local Ollama model. Hooks, prompt cards and messages work as on the plan, but how well the model follows a long brief and uses tools is up to the model, so give it well-specified work. Effort isn't passed. A child never inherits your provider: pass `--provider` to put it on one. `--model auto` lets devbox pick a low-cost model within the limits the user set in Settings, Providers; the spawn prints which. `devbox models` (MCP `provider_models`) lists the candidates with an estimated cost per ticket, a public benchmark score and the context, `*` on the one picked now: read it when a ticket needs more than the pick, and name that model instead. When nothing fits, the spawn is refused with the reason: name a model, use `plan`, or ask the user to change the limits. A provider can have a spending limit: near it, or when the spend can't be read, the spawn prints a warning; once it is reached the spawn is refused. Then use another provider or `plan`, or ask the user to raise the limit; don't retry before the reset time in the error.
- **pi** (`--agent pi`): uses Pi's own login and model catalog; `--provider` is refused. Requires Pi 1.12.0 or newer and the managed extension.
- **codex**: a well-specified, self-contained coding piece, a second model's independent take (a review that should not share your blind spots), or when Claude capacity is the constraint. Leave `--model` unset to use the Codex CLI's configured default.
- Check Codex is usable before relying on it: `devbox doctor` shows `logins.codex`, and spawn prints a warning when a local `codex login status` reports no login. A provider set up with its own API key can work without a login, so the warning never blocks.

## When to spawn
- The work splits into pieces that don't touch the same files and don't wait on each other.
- Each piece can be stated precisely enough that a cheaper agent can finish it without you.
- Don't spawn for small or strictly serial work; doing it yourself is faster than briefing.

## Briefing a child
Use a stronger coordinator with cheaper children (see Picking a model). A cheap child needs a real spec, because it can't see your context:
1. **Objective**: one or two sentences on the outcome, not the steps.
2. **Files and contracts**: which files it may change, and the interfaces/behaviour it must preserve or provide.
3. **Acceptance checks**: exact commands that must pass.
4. **Definition of done**: what to hand back (branch, PR, summary) and what is out of scope.

Spawn appends a few sentences to the prompt that name you and teach the child the protocol, so it needs no skill: ``devbox-msg send parent --kind question "..."`` for an ambiguity, `--kind blocker` when it is blocked, and ``--kind done "<one line>"`` only for work with no PR (devbox reports its PR and CI to you itself). Messages reach it in its prompt, so it never reads an inbox. Answer its questions rather than letting it stall.

### Pull requests: draft, then ready
Children open PRs as drafts (`gh pr create --draft`) and mark them ready (`gh pr ready`) when the work is done from their side; spawn's appended line says so. Ready means "review me". Devbox's PR watcher tracks every child's PR (draft, ready, checks failed, changes requested, approved, merge-ready, merged, closed), so neither you nor the child needs `gh` to see where a PR stands. Under the merge policy "after the PM's OK", devbox merges a child's PR only once you run `devbox merge-ok OWNER/REPO#N --sha SHA` on the commit you reviewed (see devbox-msg).

You hear about your children as one digest message (`kind: update`, from `devbox`) per wake, never one message per event: children starting, PR transitions, merges, children ending and finishing (a PR ready with green checks, linked, or a `done` for work with no PR), new prompts and how each prompt ended ("the user approved the plan", "the user answered a permission prompt (Yes)", "cleared in the terminal"). Only decisions wake you at once: a pending prompt, red checks the child gave up on, a stalled or stuck child, a refused merge, a child that ended without reporting. Finished children and PRs to merge by hand are rolled up into one wake, timed by your prompt cache. Other news rides along in one `quiet since last wake` line. A child that is waiting on a prompt and has also messaged you is listed with both.

`devbox prompts [--child NAME]` (MCP `session_prompts`) shows the pending prompts of your descendants: the question, plan or command each one waits on. It is read-only. Only the user answers prompts, from the dashboard; you can advise the user or message the child.

### Waiting: end your turn, don't poll
The digest wakes you when something needs a decision, so between decisions end your turn. Every poll re-reads your whole context. For anything the digest doesn't cover, hand the wait to devbox with `devbox watch` (MCP `session_watch`), then end your turn. devbox sends you one message when the condition is met, or when the watch gives up (default 2h, `--timeout` up to 24h):

- `devbox watch child NAME --until finished|asks|ended`: a descendant has been done or idle for a minute with no prompt and no CI wait of its own, reports done, or ends; it has a pending prompt or sends a question or blocker; or it ends.
- `devbox watch pr OWNER/REPO#N --until merged|green|red`: the PR merges, its CI passes, or a check fails.
- `devbox watch run OWNER/REPO --workflow release [--ref v1.4.0] --until completed`: a workflow run, such as a release, finishes.
- `devbox wait-ci OWNER/REPO@SHA`: the build on a commit, such as the merge commit on main.
- `devbox watch list` and `devbox watch cancel [ID...]`.

A child told to hold for another PR ("rebase after #N merges") registers `devbox watch pr OWNER/REPO#N --until merged` and ends its turn; devbox shows "Waiting on #N", exempts it from stall and unreaped checks, and wakes it on the merge, so you send no "#N is merged, go". Say so in its launch prompt. A child waits on its own PR with `devbox wait-ci` (or `devbox wait-ci OWNER/REPO#N`) and ends its turn, never `gh pr checks --watch`. devbox sends it one `github` message when the checks pass or one fails, with the failed jobs' log tails. `CI cancelled on …` means a check was cancelled (superseded, or GitHub had no runner) and none failed, so it reruns that check instead of changing code. If wait-ci refuses because the gateway's `gh` can't read GitHub, the child sends you a `blocker` with that message.

Don't write until/while/sleep loops. Don't run `gh pr view`, `gh pr checks` or `gh run` to check on state: the digest and the watches report it. Use `gh pr view` only to read a PR you are reviewing.

### More than one PR: stack them
When the work needs several PRs, or a follow-up is ready before the first merges, the child shouldn't wait. Tell it to stack:
1. Branch from the previous PR's branch, and open the next PR against it: `gh pr create --draft --base <previous branch>`. Its diff then shows only the new work. Start the body with `Stacked on #N`.
2. devbox reports each PR to you as it goes ready and green; the child sends no `done` for them.
3. When the PR below is squash-merged, rebase onto the default branch and retarget: `git rebase --onto origin/main <previous branch>`, `git push --force-with-lease`, `gh pr edit <N> --base main`.

Review a stacked PR against its base and merge bottom-up. Don't merge a PR while the one it's stacked on is open, and don't end the child while a PR in its stack is open.

## Collecting results
- Questions, and `done` reports from children whose work has no PR, arrive in your prompt; there is no inbox to check.
- To be told when a child is done, run `devbox watch child NAME --until finished` and end your turn (see Waiting above).
- `devbox wait <child>... --state done [--timeout 30m]` blocks until every named child is in the state (`done`, `idle`, `waiting`, `working` or `ended`; `ended` = the session is gone), without polling: the server holds each request and answers on change. Exit code 0 reached, 1 timeout (no timeout = wait forever), 2 unknown session, 3 other error such as naming a session that isn't your descendant. Only your own descendants may be waited for, the same limit as `devbox kill`. It holds your turn open, so keep it for short waits in a script. The MCP `session_wait` tool does the same (`names`, `state`, `timeout_seconds`, default 600) and returns `reached`, `timed_out`, `states` and `unknown`.
- Review the child's branch or PR yourself before reporting it done.
- End finished children with `devbox kill NAME...`, or `devbox kill --children` for all of yours that are done or idle with no unread urgent messages (lists them and asks first; `--yes` skips the prompt). `devbox kill --self` ends your own session; without `--self` the calling session is refused. The MCP `session_kill` tool does the same but only for your own children and yourself; `devbox kill` over the control socket has the same server-side limit (your descendants and yourself). Exit code 0 only if every named session was ended.
