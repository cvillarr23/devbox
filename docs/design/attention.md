# Attention

Which sessions need you now, and why. Every session has an attention **level** and a **reason**, separate from its agent state (waiting, working, done, idle). The level comes from a cause and clears when the cause resolves or you act on it. Viewing a session doesn't clear it.

The attention UI, auto-nudge and graph halos build on this contract. The model is `app/devbox/runtime/attention.py`. The status hub (`runtime/status_hub.py`) applies it on every tick, on the gateway, to the tree node it already built. A remote session is therefore judged by the same rules and the same data as a local one, and no helper capability is involved. The one exception is `stuck`, which the gateway can only see for local sessions.

## On the node

Every tree node (`/api/sessions`, the PM tree and its stream, `GET /api/events`) carries:

```jsonc
"attention": {
  "level": "needs",              // needs | check | ontrack | idle
  "reason": "pr_ready",          // see Reasons
  "ref": "acme/web#231",         // the PR ref or prompt id behind the reason; absent when there is none
  "since": 1767614400.0,         // when the cause began: its own stamp, else when the gateway first saw it
  "rev": 3,                      // the attention record's rev, for base_rev on writes
  "seen_at": 1767614500.0,       // only when the user has seen this cause
  "snoozed_until": 1767618000.0, // only while a timed snooze hides a cause that would raise attention
  "snooze_next_event": true,     // only while a next-event snooze does
  "workflow": "ticket",          // ticket | spike | pm | none
  "steps": [{"id": "plan", "state": "done"}, {"id": "pr", "state": "done", "n": 2, "of": 2},
            {"id": "ci", "state": "done", "n": 2, "of": 2}, {"id": "review", "state": "you"},
            {"id": "merged", "state": "now", "n": 1, "of": 2}],
  "prs_total": 2                 // only when the session has several PRs
},
"rollup": {"needs": 2, "check": 1, "unreaped": 1}  // null for a session with no children
```

A step's `state` is `done`, `you` (it waits on the user), `now` (the first step that is neither) or `todo`. `n` and `of` are counts, present on steps that count something.

`rollup` counts a PM's descendants at every depth, not only its direct children: how many are at `needs`, how many at `check`, and how many have the reason `unreaped`. A snoozed or dismissed descendant counts at the level it shows.

## Levels and reasons

When several reasons apply, the most urgent level wins. Within a level, the reasons win in the order listed below.

| Level | Reason | Cause | Cause key |
| --- | --- | --- | --- |
| needs | `prompt` | a permission, trust or input prompt, or a waiting agent with no prompt record | `prompt:<id>` or `waiting:<since>` |
| needs | `question` | a question prompt | `prompt:<id>` |
| needs | `plan` | a plan waiting for approval | `prompt:<id>` |
| needs | `stuck` | an uninterruptible kernel wait (`DEVBOX_STUCK_AFTER`) | `stuck:<since>` |
| needs | `ci_red` | failed checks on an open PR | `ci_red:<ref>` |
| needs | `pr_ready` | an open, non-draft PR that is `ready`, `approved` or `merge_ready`, with checks done | `pr_ready:<ref>` |
| needs | `blocked` | a todo in state blocked | `blocked` |
| needs | `needs_item` | an open Needs-me item | `needs_item` |
| needs | `step` | a workflow step that waits on the user (a spike's comments) | `step:comments:<at>` |
| check | `stalled` | working, with no hook event, todo change or commit for `attention.stall_minutes` | `stalled:<progress_at>` |
| check | `unreaped` | done, under a live PM, for `attention.stall_minutes` or longer; never moves up to needs | `done:<since>` |
| check | `done` | done | `done:<since>` |
| ontrack | `changes_requested` | review asked for changes; the agent is on it | `changes_requested:<ref>` |
| ontrack | `ci_wait` | a pending `devbox wait-ci`, or checks running on an open PR | `ci_wait:<ref>` |
| ontrack | `waiting_on` | an active `devbox watch pr REPO#N --until merged`, or `devbox watch child`: the child holds for another PR or session; badge "Waiting on #N", clears when the watch ends, is cancelled or times out | `waiting_on:<ref>` |
| ontrack | `working` | working | `working` |
| idle | `idle` | nothing pending | |

**Settings → Attention → `attention.levels`** moves reasons to another level, for example `stalled=needs, done=idle`. A value that doesn't parse keeps the defaults.

**A cause resolving clears its attention.** Each reason exists only while its cause holds:

- an answered prompt leaves `prompts`;
- a merged or closed PR is no longer open;
- green checks end `ci_red`;
- input sent turns `done` back into `working`.

## Stalls

A session is **stalled** when its state is `working` and `now - progress_at >= stall_minutes * 60`. `progress_at` is the newest of:

- the agents' last hook event (`last_activity_at`);
- the newest commit or PR checkpoint;
- the last time the gateway saw the todo widget's rev change.

The status hub works this out inside its tick from data it already holds, so `Runtime.poll` gains no remote awaits. A stalled session moves to Check soon.

The same threshold makes a done child **unreaped**: its PM has neither killed it nor given it new work. An unreaped child stays at check, and its PM's `rollup.unreaped` counts it.

A session with an active `devbox wait-ci` or `devbox watch` (`holding` on the node) is neither stalled nor unreaped, and the PM digest's `stalled` events skip it: it sits in a blocking call or at its prompt on purpose. A wait past its deadline no longer counts, even before the watcher drops it.

## Workflows and steps

A session's workflow is the first of these that applies:

1. the one recorded for it;
2. `pm` when it has children;
3. `ticket` when it has a work item;
4. `none`.

devbox works out each step from events, so agents spend no tool calls on it.

- **ticket:** `plan → pr → ci → review → merged`.
  - `plan` is `you` while a plan waits for approval. It is done once a plan was asked and answered, a todo exists, or a PR exists.
  - `ci` is `you` while an open PR's checks failed.
  - `review` is `you` while a PR is ready for the user. It is done when every PR is approved or merged.
  - PRs closed without merging don't count. With several PRs, `pr`, `ci` and `merged` carry `n`/`of`, `prs_total` is set, and the PR that needs you sets `ref`.
- **spike:** `questions → artifact → comments → specs → report`. These come from milestones the status hub records in the attention record's `marks`:
  - `question`: a question prompt was seen.
  - `artifact`: the newest `artifact` checkpoint, an Artifact publish.
  - `issue`: the newest `issue` checkpoint, `gh issue create|edit`.
  - `report`: a `done` message to the parent.
  - `comments` is `you`, and raises the `step` reason, from the artifact until the next issue write. A helper older than the issue and artifact checkpoints never ticks those steps.
- **pm:** `children → merged → epic`.
  - `children` counts the direct children.
  - `merged` counts merged PRs over all the descendants' PRs.
  - `epic` is done when the PM's work item reports `CLOSED`.
- **none:** no steps.

## The attention record

`<state>/sessions/<name>/attention.json` exists on the gateway only. It is versioned by `rev` and written under the session lock.

```jsonc
{"rev": 3, "workflow": null,                              // a chosen workflow, or null to infer it
 "dismissed": ["prompt:0-3"],                             // cause keys the user dismissed
 "snooze": {"at": 1767614400, "keys": ["pr_ready:acme/web#231"], "until": 1767618000},  // or "next_event": true
 "seen": {"at": 1767614500, "keys": ["done:1767614000"]},
 "marks": {"question": 1767600000, "artifact": 1767610000}}
```

Dismiss, snooze and seen bind to the cause keys that were active when the user acted. A new cause, such as another prompt, a new done or a new stall, therefore raises attention again.

The status hub prunes keys whose cause has resolved, so a cause that comes back later (CI red again after a green run) raises attention again. It also drops a snooze that has run out. It never prunes a session that is out of reach, because its causes only look resolved.

Only `needs` and `check` causes can be hidden. An on-track or idle reason has nothing to dismiss.

## Actions

| Action | Effect |
| --- | --- |
| `dismiss` | Hides the active needs and check causes now. Dismissing a `done` or `unreaped` also clears the done itself, so the session reads as idle. |
| `snooze` | Hides them until a time (`for`: `1h`, `30m`, `2d`, `tomorrow` for 09:00 in the gateway's local time, or a unix time), or until the session's next hook event (`next_event`). They then return at the same level, unless the cause resolved meanwhile. |
| `seen` | Dims the card (`seen_at`) and keeps the level and place. |
| `unseen` | Undoes `seen`. |
| `workflow` | Sets the workflow (`ticket`, `spike`, `pm`, `none`), or `auto` to infer it again. |

They are available in three places:

- **HTTP.** The dashboard sends `POST /api/sessions/<name>/attention` with `{action, for?, next_event?, workflow?, base_rev?}`.
- **CLI.** Agents and terminals use `devbox attention dismiss|snooze|seen|unseen|workflow [--session NAME] [--base-rev N]`, with `snooze --for DUR | --until tomorrow|EPOCH | --next-event`.
- **MCP.** The tool is `session_attention`.

How a request is handled:

- **Access.** An agent acts on its own session or a descendant's. The operation is also relayed from remote targets.
- **The answer.** The reply is `{session, attention}`, with the new block.
- **Stale writes.** A stale `base_rev` gets a 409 with the current record.
- **Atomicity.** The write reads the active causes from the status hub and writes under the session lock with no await in between, so the check and the act are atomic on the event loop. It does not take `rt.lock`, which `ensure()` holds across a whole session start.
- **Timing.** Before the session's first tick there is nothing to act on, so the request is refused with 503.

`devbox spawn --workflow NAME` (MCP `session_spawn` `workflow`) records the workflow when the session starts.

## Auto actions

Two per-session settings, both off by default, act on attention. They live in the session's meta (`auto_nudge`, `auto_approve_plans`), so a remote session uses the setting recorded on it. Set them with `devbox spawn --auto-nudge --auto-approve-plans`, `devbox session set --auto-nudge/--no-auto-nudge --auto-approve-plans/--no-auto-approve-plans` (MCP `session_spawn` and `session_set`), or the SessionSettings panel the card's ⋯ menu opens. `runtime/auto_actions.py` runs them on the gateway from the status hub's last tick.

- **Auto-nudge.** When a session reaches the `stalled` reason, devbox sends the agent one urgent message from `devbox` and logs an `auto_nudge` event. A stall is identified by its `since`, so a session nudges once per stall and again only after progress resumed and it stalled anew. A stall already present when the gateway starts is not nudged.
- **Auto-approve plans.** A pending prompt of type `plan` is answered with `yes_auto` (approve, and the agent then edits without asking for each change, as a PM's delegated approval does) through the dashboard's answer path, and a `user_action` event with `via: auto` records it. Permission, trust, question and input prompts are never answered. A busy answer (the user is typing) is tried again and not logged. A failure is logged and retried up to 3 times per prompt, the last log saying it gave up; the prompt then stays open, so attention still shows it.

## Viewing

Viewing a session marks it seen; it doesn't clear its attention. The session page's `POST /api/sessions/<name>/status/ack` (sent when you look at a done session) records `seen`.

The setting **`attention.ack_on_view`** ("Clear done when I view it", off by default) restores the old behaviour, where viewing clears the done.

## In the dashboard

The UI's model is `app/web/ui/session/attention-model.js`; [Dashboard UI](ui.md) has the components.

- **Home** groups sessions by level, the oldest attention first. Idle starts folded.
- **Session card.** The reason sits on the card's name line, the step track replaces the todo bar, and the footer has the action that fits the reason, under one small badge naming the session's model. The ⋯ menu has the actions above, each only where it applies.
- **PM rail.** Rows sort by level and show the reason. PM rows show `rollup`.
- **Lifecycle strip.** The session page and the rail's selected row show it, with a line per PR.
- **Title and favicon.** Every page's title and favicon carry the number of sessions at needs, from the gateway-wide stream that one shared worker holds for every tab.
- **Browser notifications** follow the `attention` event, one per session tagged `devbox-attention-<session>`.
- **Settings → Attention** edits `attention.levels` as one level picker per reason.

## Notifications

The notifier (`runtime/notify.py`) watches each node's level. It sends one `attention` event on the gateway-wide stream (`GET /api/events`) per **entry** into needs, once the level has held for 5 seconds:

```jsonc
{"session": "api-auth", "level": "needs", "reason": "plan", "ref": "0-3", "at": 1767614400.0,
 "prompt_id": "0-3", "prompt_type": "plan", "pm": "pm-web"}   // the prompt fields only for a prompt reason
```

ntfy pushes follow the same event, outside quiet hours. The following are not entries, so they send nothing:

- a new cause while the session is already at needs;
- a session already at needs when the gateway starts;
- any Check soon reason.

A snooze running out back into needs is an entry.
