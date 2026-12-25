# Work items, PRs, CI waits and watches

## Jira work items

A session's work item can be a Jira issue as well as a GitHub issue. Jira is off until the user config (`$DEVBOX_CONFIG` or `~/.config/devbox/config.toml`, with `local.toml` over it) has a base URL; without it nothing below changes and no Jira call is made:

```toml
[jira]
base_url = "https://example.atlassian.net"   # links are <base_url>/browse/<KEY>
email = "you@example.com"                    # the Atlassian account the API token belongs to
# token_file = "~/.config/devbox/jira-token" # default: jira-token next to the config file
# api_url = "https://api.atlassian.com/ex/jira/<cloudId>"  # for a scoped token; default base_url
# epic_link_field = "customfield_10014"        # Jira Data Center's Epic Link field, used when an issue has no parent
```

`base_url` is also the `jira.base_url` setting on the Settings page. Without it a Jira key shows as text; with it the key links to the issue.

Put an Atlassian API token, and nothing else, in the token file (`chmod 600`). `DEVBOX_JIRA_TOKEN_FILE` overrides its path.

- `devbox spawn --issue ACME-123` stores a Jira item (it works without the config too; the link appears once `base_url` is set).
- Otherwise a key like `ACME-123` is read from the PR title, then from the branch (`feat/ACME-123-foo`, `ACME-123-foo`). A GitHub closing reference in the PR, or a GitHub issue number at the start of the branch, still wins.
- Titles, states, issue links and the parent (the epic) come from a read-only lookup, `GET <api_url>/rest/api/3/issue/<KEY>?fields=summary,status,issuelinks,parent` (plus `epic_link_field` when set), made on the PR watcher's once-a-minute cycle and cached for 5 minutes. Building the session tree never calls Jira, so a slow or unreachable Jira only leaves titles blank. A missing token, a refused login (401/403), an unknown key (404) or a network error is logged once and otherwise ignored; the token is never logged.

## Title, work item and PRs

Each session has a title (80 characters), a work item and a list of PRs that may span repos. The cards and the PM rail show the work item and one row per PR with its live state.

- `devbox spawn --issue ACME-123` sets the work item at the start; `devbox session set [--title T] [--issue REF] [--pr OWNER/REPO#N]... [--remove-pr OWNER/REPO#N]...` changes them later (`--issue ""` clears the work item). Agents can use the `session_set` MCP tool (`title`, `issue`, `add_pr`, `remove_pr`). The session page's Work widget edits the same fields through `POST /api/sessions/<name>/work`, which takes the `session set` fields and sends only what changed.
- A work item's epic is its parent issue: GitHub's sub-issue parent of the PR's closing issue, or Jira's parent (else its Epic Link). It comes with the lookups above, at no extra cost, and the graph and the history index group sessions by it.
- The PR watcher tracks every PR it matches to the session (view URL in the body, or the checked-out branch) plus every PR in the session's `prs` list, whichever repo or author. A listed PR is handled like a matched one: its lifecycle and finished reports reach the session's log and its parent's, and the session gets the merged, review and failed-check messages, but the watcher never merges it. A PR that two sessions list belongs to the first. A listed PR that opened before the watcher started is recorded silently.

## CI waits (`devbox wait-ci`)

The watcher and CI waits run `gh` on the gateway, so the gateway's `gh` must be logged in ([GitHub login](github.md)). While the watcher's last read failed because `gh` is logged out, its token was refused or `gh` is missing, `devbox wait-ci` refuses a new wait with the reason (`devbox cannot check CI: the gateway's gh is not logged in (Settings → Integrations → GitHub, gh auth login or GH_TOKEN)`), since the wait could only time out. `--list` and `--cancel` still work. A login under **Settings → Integrations → GitHub** clears that state at once; a login some other way counts after the watcher's next pass, within a minute.

An agent hands a CI wait to devbox instead of running `gh pr checks --watch`, a sleep loop or a monitor: `devbox wait-ci [PR]` (MCP `ci_wait`) stores the wait in `<state>/ci-waits.json`, returns at once, and the agent ends its turn. PR is `OWNER/REPO#N`, a PR URL or a number in the repository of the session's own PR; without one it is the session's PR (the one the watcher matched, else the last in its `prs` list). `--timeout DUR` (default `2h`, at most `24h`, at least a second), `--list` and `--cancel [PR]` (a cancel from a pane cancels only that pane's waits). A wait belongs to the calling pane, so two agents of one session can each wait on the same PR, and to the session's UID, so a later session that reuses the name never inherits it.

While any wait is pending, the runtime polls the waited PRs and commits every 15 seconds, at most four fetches at a time, in a background task that never overlaps itself and is cut off after two minutes, so a slow GitHub never holds up the sessions (the full watcher pass stays at once a minute).

For a waited PR the gateway also listens for GitHub's push events with `gh event listen --follow` (check suite finished, head changed, PR merged or closed; event subscriptions are a GitHub preview). An event, or the stream attaching again, reads the PR within about a second, and the 15-second poll skips that PR while its stream is attached. Polling carries on for commit waits (events cover PRs only), for a PR whose head has a commit status still pending (statuses send no events), no checks yet, or a pass or cancel less than 30 seconds old (no event ends that window), for a PR whose listener could not attach or dropped (it is retried after 15 seconds, doubling up to ten minutes), and for PRs past the first ten, since an account holds a limited number of subscriptions. `devbox doctor` shows the listeners and what they saved under `ci_push` (`events`, `pushed_reads`, `skipped_polls`), and the `push` entry under `github` says whether they attach. Each wait ends with one `github` message to its pane, always urgent (whatever the session or `[messages]` settings say about `github`), so an idle agent gets the usual nudge line:

- `CI passed on o/r#12 at abc1234: 6 checks (URL)` once every check of the head commit completed, none failed, the commit's overall rollup is not pending and the newest check finished at least 30 seconds ago. GitHub creates some checks only after others ran (a job that `needs` another, a second workflow), so a pass read right after the first check finished may be missing checks that do not exist yet; the wait reads again instead.
- `CI failed on o/r#12 at abc1234: test (2 still running) (URL)` as soon as one check fails (including `ACTION_REQUIRED` and `STALE`), without waiting for the slower ones, or when the rollup failed on a check past the first 50 the query lists. The first three failed GitHub Actions jobs follow with their links and log tails, read server-side from the job's own log (`gh api repos/o/r/actions/jobs/N/logs`), which exists once the job finished even while the rest of its run goes on: the lines up to the first `##[error]`, at most 12 lines or 800 characters each.
- `CI cancelled on o/r#12 at abc1234: macos (URL)` once nothing is still running, the newest check finished at least 30 seconds ago and a check was cancelled but none failed. GitHub cancels a check when a newer run supersedes it or when it finds no runner (macOS capacity), so a cancel says nothing about the code: no log tail follows, and the wait does not keep waiting for a rerun that may never come. Rerun the cancelled check, or push, which moves the wait to the new head commit. A cancelled check next to a failed one is left out of the `CI failed` message, and one next to a running check waits for that check first. The watcher's `Failed checks` blocker does not list cancelled checks either. Skipped and neutral checks count as done, like passed ones.
- `Stopped waiting for CI on o/r#12 after 2h with build still running (URL)` when the timeout passes; `No checks reported on o/r#12 …` when the head commit still has no checks five minutes after the wait began; `o/r#12 was merged; stopped waiting for its CI` or `… was closed …`; `GitHub has no PR o/r#12 that devbox can read …` at once when GitHub says the PR or repository does not exist; `Stopped waiting for CI on o/r#12: the gateway's gh is not logged in (…)` (or `GitHub refused the gateway's gh token …`, `gh is not installed on the gateway`) at once when a read fails that way. Other read errors are retried until the timeout, and a wait none of whose reads worked says why when it times out: `Stopped waiting for CI on o/r#12 after 2h: could not read it from GitHub (HTTP 502: Bad Gateway) (URL)`.

A push while waiting moves the wait to the new head commit. A message that cannot be delivered keeps the wait, and is tried again on each poll until an hour past its deadline. A cancel or a restart of the wait while a poll is fetching wins over that poll. While a session waits on its own PR, the watcher's `Failed checks` blocker holds back the new failures, since the wait reports them; once the wait has reported them to the PR's owner they are not repeated, and if the wait is cancelled first the blocker sends them. A wait on another session's PR leaves the owner's blocker alone. Waits of ended sessions are dropped. Reviews and merges keep arriving as before, with or without a wait.

A wait can also name a commit outside any PR: `devbox wait-ci OWNER/REPO@REV`, where REV is a SHA, a branch or a tag. Use it for the build on `main` after a merge or a release tag's workflows. The first poll pins the wait to the commit REV names then, so a later push to the branch does not move it. For the merge commit itself, give its SHA: `devbox wait-ci o/r@$(gh pr view 12 --json mergeCommit -q .mergeCommit.oid)`. The messages are the same, with the commit's page as the link (`CI passed on o/r@main at abc1234: 3 checks (https://github.com/o/r/commit/…)`). A REV that GitHub cannot resolve is retried until the timeout.

## Watches (`devbox watch`)

`devbox watch` (MCP `session_watch`) hands devbox a wait that is not a PR's CI, so a PM or an agent ends its turn instead of looping on `gh pr view`, `gh run watch`, `devbox wait` or `sleep`. Like a CI wait, a watch returns at once. It is stored in `<state>/ci-waits.json` with the calling pane and the session's UID. Each watch ends with exactly one urgent message (`github` for a PR or run, `update` for a child), when its condition is met or when it gives up. It survives a gateway restart. `--timeout DUR` defaults to `2h`, at most `24h`. A PR or run watch is refused while the gateway's `gh` is logged out, its token is refused or `gh` is missing.

- `devbox watch pr [PR] --until merged|green|red` watches a PR: `OWNER/REPO#N`, a PR URL or a number, by default the session's own. It reads the PR on the same 15-second poll and push events as a CI wait.
  - `merged`. When the PR merges: `o/r#12 merged; `devbox wait-ci o/r@<sha>` waits for the CI of its merge commit (URL)`. When it closes unmerged: `o/r#12 was closed without merging (URL)`. It does not read CI.
  - `green`. When the head commit's CI passes, with the `CI passed …` message. A failed or cancelled check does not end it: the PR's owner is expected to fix it, and a push moves the watch to the new head. On a timeout, the message names the last verdict: `Stopped waiting for green CI on o/r#12 after 2h; CI failed at abc1234: test (URL)`.
  - `red`. On the first failed check, with the `CI failed …` message and its log tails. Passing CI does not end it, because a later push can still fail.
  - A `green` or `red` watch also ends when the PR merges or closes, or when the head has no checks five minutes after the watch began, as a CI wait does.
- `devbox watch run OWNER/REPO --workflow W [--ref R] --until completed` watches a workflow run, such as a release. W is the workflow's name, file name or id, and R limits it to runs on a branch or tag.
  - The watch is refused at once when `gh run list` cannot list that workflow, with gh's reason.
  - It follows the newest matching run that is still going, or that was created at most five minutes before the watch began. So a run triggered by the push just before `devbox watch` counts, and an older finished run does not. If there is no such run yet, it waits for one.
  - It ends when the run completes: `release run 81234 on v1.4.0 succeeded in 21m (URL)`, or `… failed after 4m (URL); `gh run view 81234 -R o/r --log-failed` shows why`. On a timeout it says either `… no run started` or `… run 81234 is still in_progress`.
  - Runs have no push events, so a run watch is polled every 15 seconds.
- `devbox watch child NAME --until finished|asks|ended` watches a descendant session, at any depth, and sends an urgent `update` message. It ends with one of:
  - `kid reported done: <first line>`
  - `kid ended its turn with nothing pending (o/r#5 ready)`
  - `kid has a permission prompt pending: …`
  - `kid asked a question: …` or `kid is blocked: …`
  - `kid ended`, which also ends an until-finished watch, or `kid ended before it asked anything`

  See [PM workspace: waiting without polling](pm-workspace.md#waiting-without-polling) for when each condition counts.
- `devbox watch list` lists the session's watches and CI waits, each with its id. `devbox watch cancel [ID…]` cancels those ids, or all of them. `devbox wait-ci --list` and `--cancel` still touch only CI waits.

A `merged` or `green` watch on a session's own PR does not hold back the watcher's `Failed checks` blocker, since its message reports no failures. A `red` watch holds it back, as a CI wait does. Only CI waits and `green`/`red` watches show as the session card's CI wait.

