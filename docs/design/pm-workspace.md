# Design: the PM workspace

A **PM session** is a devbox session whose agent coordinates several **child sessions**. It spawns them with `devbox spawn`, briefs them, answers their questions and reviews their PRs. Today the user manages those children by jumping between browser tabs, reading `devbox msg inbox`, and opening each child's terminal to find the one that is stuck on a prompt.

This document designs a workspace inside the PM's own page. From there the user can:
- see every child's live state, branch, PR, CI and review status, and unread messages
- see and answer each child's pending prompt (questions, plan approvals, permission requests, folder trust, idle input) without opening the child's terminal
- move between children inside the PM tab, and drop into a child's full terminal with one click and come back

The design covers both desktop and phone.

Claims about agent hook payloads and terminal behaviour are marked **verified** (observed on Claude Code 2.1.289, Codex CLI 0.160, and Zellij 0.41.2 and 0.46.2, as noted) or **unverified** (taken from documentation or inferred, and to be checked by the implementing ticket).

## Contents

1. Goals and non-goals
2. Building blocks that already exist
3. Information architecture and wireframes
4. Data model
5. API and events
6. Pending prompts: capture and answer
7. Acting as the user: security model
8. Transport and cost
9. Membership: adopt, detach, parent gone
10. Remote-target children
11. Coordination in code, not in tokens
12. Work items: issues now, Jira later
13. Phasing
14. Behaviour and edge cases
15. Risks and open questions

## 1. Goals and non-goals

**Goals**

- A user can run a PM with 4 to 10 children for a day without opening a child terminal except by choice, on a desktop browser and on a phone.
- Each child's pending prompt is shown with its structure (question and options, plan text, tool and command), and is answered with the matching control.
- An answer reaches the agent only while the same prompt is still pending. A stale answer is refused and is never typed into whatever came next.
- Every action taken as the user is explicit, confirmed in proportion to its risk, and audited. Agents can't trigger these actions.
- The page stays cheap with 10 children and several open tabs, and it works for children running on remote targets.

**Non-goals**

- Agents acting for the user on other agents (delegated control). This design builds the primitive that feature would call, but grants and policies are out of scope.
- A general multi-user permission model. Devbox is single-user. "The user" means whoever is signed in to the dashboard.
- Replacing the terminal. The full terminal stays one click away and remains the place for direct work.
- Mirroring Claude subagents or background jobs as children. They are a later phase.

## 2. Building blocks that already exist

| Piece | What it gives this design |
|---|---|
| Status hooks and Pi extension bridge (`devbox-status hook`, `pi-event`, `pi-boundary`) | Claude Code and Codex hooks, and the managed Pi extension through the lifecycle bridge, write `sessions/<s>/agents/<pane>.json` with `state` (idle, working, waiting, done), `since`, `session_id` and `cwd`. Claude is wired for SessionStart, UserPromptSubmit, Pre/PostToolUse, PostToolUseFailure, PermissionRequest, Stop, StopFailure, SubagentStart/Stop, PreCompact, SessionEnd and Notification (`permission_prompt`, `elicitation_dialog`). Codex is wired for SessionStart, UserPromptSubmit, Pre/PostToolUse, PermissionRequest, Stop, SubagentStart/Stop, PreCompact, SessionEnd and Interrupt. Every event and what it does is in [the hook index](../reference/hooks.md). The record says *that* an agent waits, not *what* it waits for. |
| Codex daemon status (`devbox/agents/codex_daemon.py`) | Codex threads report `waitingOnApproval` or `waitingOnUserInput` through the local app-server socket, read only. |
| Parent links | The session meta `parent` is `"session"` or `"session:pane"`. `devbox_store.child_links()` lists children. Spawn writes the link, and `--to parent/children/siblings` addressing, `kill` and `wait` restrictions all use it. |
| Messaging | A durable per-session inbox. The sender comes from the connection, never from a field. Urgency is configurable. Idle agents get a one-line nudge typed into their pane (`pane_input.type_line`), never while the agent is working or waiting. |
| PR watcher | One GitHub GraphQL search of the user's PRs per minute. It maps a PR to a session by the session's view URL in the PR body, or by repository and branch (also for remote targets, through the helper), and sends merge, review and failed-check messages. It stores only which events it has already sent. |
| Auth boundary | Agents reach the server over a Unix socket (policy `unix`), or over the remote helper's relay. The browser reaches it over HTTP with a token, an upstream auth proxy, or Cloudflare Access. `_dashboard_only()` refuses the socket and requires an `Origin` header. |
| Remote targets | Sessions can run on ssh or Kubernetes targets. A helper there runs hooks, holds inboxes, and answers a `snapshot` RPC every second with each session's status and unread count. |
| View page | `/view/<name>` is a terminal iframe (xterm through ttyd, or the Driftty mobile client) plus a sidebar of pluggable widgets. It polls `/api/sessions/<name>/status` every 2 seconds and reconnects a disconnected session when opened. |
| Push notifications | ntfy notifications for `waiting` and long-running `done`, with no prompt text, quiet hours and a deep link to the view. |

## 3. Information architecture and wireframes

The PM workspace is **the PM's own `/view/<pm>` page**, not a new page. A session with children (or with `?workspace=1`) gets a left **workspace rail**. Sessions without children look exactly as they do today.

The rail is one of the page's three panes (rail, terminal, widgets; see [Dashboard UI: session page layout](ui.md#session-page-layout)). At 1440px and wider it can be resized and folded to a column of status dots. Below 1440px it shows as dots, and its expand button opens the full rail over the terminal until a pick or Escape.

The rail lists, from the top:
1. **Needs me** (was Prompts): the subtree's pending prompts plus its open Needs-me items (#369), with one count. Selecting it opens the queue: prompts first, then the items in Decide and Do / check sections.
2. **Messages** (phase 2): every thread between the PM and its children, unread first. The PM thread also shows the gateway's own notices (`devbox` wake rollups, `github` merge notices), labelled by sender. A child that ended keeps a read-only thread, marked ended, while the PM's inbox holds its messages; it is keyed by name. A thread shows each message's kind, direction and time, and has a compose box that sends *as the user*, to that child or to all children. The ✉ counts in the top bar and on child rows open the matching thread.
3. **The PM itself**: selecting it shows the PM's terminal, which is the default.
4. **Each child**: state dot, name, PR badge, unread count and last activity. Grandchildren are collapsed under their parent, with a count and an aggregate state ("2 working, 1 waiting"). They expand in place.
5. **Ended (n)**: collapsed, children that ended in the last 24 hours.
6. **Shells**: plain shell sessions opened from this page (below).
7. **+ New child…** and **+ Shell** actions.

**Adding a child.** **+ New child…** opens the existing spawn form (name, agent, provider, model, permission mode, worktree branch, prompt) with this PM preset as the parent. It calls `POST /api/spawn` with `parent: <pm>`. That route is dashboard-only when `parent` is set, and it is a user action, audited. The result is the same as the PM running `devbox spawn`, including the parent link and the spawn limit.

**Prompt cards show each choice once.** A card's choices *are* its controls: a plan card has three buttons, "1 Approve, auto-accept edits…", "2 Approve, review edits…" and "3 Request changes…" (which opens the feedback box). Each carries the digit the terminal dialog uses, so the card lines up with the live terminal below it. There is no separate list of options above the buttons.

**Question cards.** Options are full-width rows: the digit the terminal uses, the label, and the description under it. Single-select rows answer on tap. Multi-select rows toggle a check mark. "Type something" is the last row and expands into a text box. All questions from one `AskUserQuestion` call share one card with a step per question and a review step, the same shape as the terminal's tabs.

**Context on every card.** A collapsed "Why it's asking" line shows the agent's last message before the prompt, so a card in the Prompts queue makes sense without the terminal. The hook payload doesn't carry that text, but it does carry `transcript_path` (verified). At capture time, the hook reads the transcript's last assistant text entry and stores it capped at 2 KiB in the prompt record's `context`. The transcript is the agent's internal format, so this is best effort (**unverified** across versions). An unreadable transcript leaves `context` empty, and the card still works.

**The shared browser.** Devbox runs one shared Chrome per instance, viewed over noVNC. It is what `devbox open` targets for remote sessions, and it is where the user signs in for agents. On the PM page:
- **Browser** in the top bar opens it as a main-area tab, next to the PM terminal, Prompts, the selected child and shells. Today it opens as an overlay.
- When a child opens a page there, its rail row shows a 🌐 marker and the browser tab gets a dot. The tree stream carries each child's `last_remote_open`, which the browser module already tracks per session. The page does not switch to the browser on its own when a *child* opens one, only when the PM does, as today.
- Links a child opens for the viewer's *own* browser (local target) show in that child's pane under "Links from agents", with the same claim-once behaviour as today's widget. The PM's sidebar widget lists them for all children.
- On a phone the browser is a link out to the noVNC page.

**One-off commands.** **+ Shell** creates a plain session with no agent, in the PM's environment and working directory, named `<pm>-sh<n>`. Its meta has `kind: "shell"` and `parent: <pm>`. It opens as a main-area tab and is listed under Shells in the rail. A shell is a separate session, so a quick command never lands in an agent's prompt. Nudges, prompt capture, the digest and the spawn limit ignore shells. Closing its tab ends it after a confirm, or it can be kept for later. The main area shows its open views as tabs: the PM terminal, Prompts, the selected child and any open shells.

The main area shows one of three things:
- the PM terminal
- the prompt queue
- a **child pane** with:
  - a header: state, branch, PR, CI and review
  - the child's pending prompt card, if any
  - its recent messages with the PM
  - notes and todo progress
  - the child's **live terminal, shown by default and read-only**, under the header and prompt card, so a plan or permission can be checked against what is on screen before answering. **Hide terminal** collapses it, and the choice is remembered per PM.

Each child's terminal is loaded once and stays connected, like the PM's own, so switching back to a child shows its screen at once with no reload. The PM's children are loaded ahead, one at a time, and any other child joins when first viewed. The page keeps at most 8 (`FRAME_CAP`) and drops the least recently viewed one past that, or a child that ended or disconnected.

**Typing into a child without leaving the PM tab:** the selected child's terminal is live. It is the normal terminal connection (the same one the full view uses), and a click or a tap goes straight into it, so the first key already reaches the agent. There is no typing mode to start or stop. Rules:
- A key or a tap in the terminal takes this tab's **user-typing lease** on the child, and the lease is dropped 10 seconds after the last key or when the terminal loses focus (see [Typing collisions](#14-behaviour-and-edge-cases)). Focus alone never takes it.
- The only signal is a "⌨ typing" chip in the child's header and a focus ring on the terminal. The chip's slot is always there, so neither moves the layout. Another tab sees "⌨ typing elsewhere", and its prompt buttons for that child pause until the lease ends. The typing tab's own buttons stay on: pressing one moves focus off the terminal, and the page drops its lease before it sends the answer.
- Keystrokes go straight to the terminal, as in the full view. They are not audited one by one. Each burst of typing (a new lease) is recorded as a `user_action` (`action: "terminal_input"`).
- Switching to a child never focuses its terminal by itself, so a stray `1` typed while reading a plan can never approve it. Only the selected, shown terminal takes input: every other frame is `inert` (no focus, keys or pointer). ttyd focuses its terminal whenever its socket opens, also in a hidden frame loading ahead. The page refuses that focus unless a click or tap in the shown frame, or Tab, came just before, and it hands focus back to the terminal the user was in.
- **Esc** is not captured, so it reaches the agent (to interrupt Claude, for example).

**Open full terminal** stays for longer work (resize, scrollback, the child's own sidebar).

**Maximize ⤢** (desktop only) makes the child's terminal fill the window below the top bar, without leaving the workspace. The frame host is laid over the whole area instead of over the slot, so the iframe is resized in place: no reload, scrollback intact. The rail and the pane are hidden (the pane with `visibility:hidden`, so layout and the PM's terminal keep their sizes). A floating **Restore** control and Esc, when focus is outside the terminal, bring the layout back. Switching children stays maximized; leaving child mode does not. The state is per page and not saved.

**Open full terminal** navigates to `/view/<child>?from=<pm>`. That page shows a "← Back to <pm>" chip in its toolbar, which returns to `/view/<pm>?child=<child>` with the same child selected. The browser's back button does the same. The existing right-hand sidebar (notes, agents, settings) stays and always belongs to the PM.

The dashboard groups session cards by parent. A PM card shows a child count and an aggregate state. A child whose parent has ended is marked "parent ended" and gets an **Adopt** action.

### Desktop: a child selected

```
┌──────────────────────────────────────────────────────────────────────────────────────────────┐
│ ← sessions   pm-billing (PM)                                  ✉ 2   ● connected        [≡]  │
├────────────────────┬───────────────────────────────────────────────────────┬─────────────────┤
│ ⚑ Prompts      3   │ billing-api   ● waiting · plan approval        12m     │ Notes           │
│────────────────────│ feat/invoice-retry · PR #41 ◐ checks · review: —      │ Agents          │
│ ▣ pm-billing   ●   │ [Open full terminal ↗]  [Hide terminal ▴]  [Message]  │ Settings        │
│────────────────────│───────────────────────────────────────────────────────│                 │
│ ● billing-api  ⚑   │ ┌ Plan approval ── claude · pane 0 · 12m ───────────┐  │                 │
│   PR#41 ◐  ✉1  12m │ │ ## Retry failed invoices                          │  │                 │
│ ● billing-ui   ◌   │ │ 1. Add a retry queue in invoices/retry.py ...     │  │                 │
│   PR#42 ✓  ·   2m  │ │ 2. ...                                (scrolls)   │  │                 │
│ ● billing-docs ✓   │ │───────────────────────────────────────────────────│  │                 │
│   PR#43 ✓✓ merged  │ │ [1 Approve, auto-accept edits…]                   │  │                 │
│ │ [2 Approve, review edits…]                        │  │                 │
│ │ [3 Request changes…]                              │  │                 │
│ └───────────────────────────────────────────────────┘  │                 │
│                    │ Messages with pm-billing                               │                 │
│                    │  10:02 → question  "Which retry backoff?"              │                 │
│                    │  10:05 ← update    "Use exponential, cap at 1h"        │                 │
│                    │ Todo 3/7 · notes: "blocked on fixture…"                │                 │
└────────────────────┴───────────────────────────────────────────────────────┴─────────────────┘
 legend: ● working  ⚑ waiting on a prompt  ✓ done  ◌ idle   ◐ checks running  ✓✓ merged  ✗ failed
```

### Desktop: the prompt queue

```
┌────────────────────┬──────────────────────────────────────────────────────────────────────────┐
│ ⚑ Prompts      3   │ 3 pending · oldest first                                                │
│ ...                │ ┌ billing-api · plan approval · 12m ───────────── [open child] ┐        │
│                    │ │ (plan, collapsed to 6 lines)  [Show full plan]                │        │
│                    │ └───────────────────────────────────────────────────────────────┘        │
│                    │ ┌ billing-ui · permission · Bash · 3m ─────────── [open child] ┐        │
│                    │ │ $ npm install --save-dev vitest                               │        │
│                    │ │ [Allow once]  [Always allow…]  [Deny]  [Deny with note…]      │        │
│                    │ └───────────────────────────────────────────────────────────────┘        │
│                    │ ┌ billing-mig/schema · question · 1m ─────────── [open child] ┐        │
│                    │ │ Migration tool?   ( ) Alembic — fits existing setup           │        │
│                    │ │                   ( ) Raw SQL — fewer deps                    │        │
│                    │ │                   ( ) Other: [__________]        [Send]       │        │
│                    │ └───────────────────────────────────────────────────────────────┘        │
└────────────────────┴──────────────────────────────────────────────────────────────────────────┘
```

### Phone

On a phone the rail becomes a bottom tab bar with five tabs: Needs me (prompts and items, one badge), Children, Graph, Terminal (the PM's) and Widgets (the session's widget host, full screen). Cards are full width and actions sit in a sticky bar within thumb reach. A plan approval opens the plan full screen. The approve actions stay disabled until the plan has been scrolled to its end, or the user taps "Show all" and then scrolls it. Children's terminals open in the mobile client at `/view/<child>?display=mobile&from=<pm>`.

```
┌─────────────────────────────┐   ┌─────────────────────────────┐   ┌─────────────────────────────┐
│ pm-billing          ✉2  ●  │   │ ← billing-api  plan · 12m   │   │ pm-billing          ✉2  ●  │
├─────────────────────────────┤   ├─────────────────────────────┤   ├─────────────────────────────┤
│ ┌ billing-api ───── 12m ┐   │   │ ## Retry failed invoices    │   │ ● billing-api   ⚑  PR#41 ◐ │
│ │ Plan approval         │   │   │ 1. Add a retry queue ...    │   │ ● billing-ui    ●  PR#42 ✓ │
│ │ Retry failed invoices │   │   │ 2. Backoff: exponential...  │   │ ● billing-docs  ✓  merged  │
│ │ [Review plan  ›]      │   │   │ 3. Tests: ...               │   │ ▸ billing-mig   ●  1 ⚑     │
│ └───────────────────────┘   │   │ ...                         │   │ ▸ Ended (2)                │
│ ┌ billing-ui ─────── 3m ┐   │   │ (end of plan ✓)             │   │                             │
│ │ Bash: npm install …   │   │   │                             │   │  tap → child card           │
│ │ [Allow once] [Deny ▾] │   │   ├─────────────────────────────┤   │  long-press → terminal      │
│ └───────────────────────┘   │   │ [Change…]  [Approve (2) ▾]  │   │                             │
├─────────────────────────────┤   ├─────────────────────────────┤   ├─────────────────────────────┤
│ ⚑ Prompts 3 │ Children │ >_ │   │ ⚑ Prompts 3 │ Children │ >_ │   │ ⚑ Prompts 3 │ Children │ >_ │
└─────────────────────────────┘   └─────────────────────────────┘   └─────────────────────────────┘
```

**Why kept terminals, read-only until clicked:** every embedded terminal is another ttyd WebSocket and another Zellij client attached to the child. Children are mostly viewed from the PM tab, and the first version paid for its single client with a cold load (page, attach, redraw) on every switch and on every click into the terminal. Now the page keeps one writable connection per child, up to 8, so the cost is up to 8 idle clients per PM tab in exchange for switches with no reload. Read-only means a stray keypress in the PM tab can't reach a child. That is enforced in the page (`inert` plus a click overlay), not by a second read-only ttyd. On a phone the terminal stays behind the `>_` tab, since there is no room for it beside a card.

**Sizing.** Zellij sizes a session to its smallest attached client (verified on 0.41.2 and 0.46.2). The kept frames all sit in one box of the same size, so they agree with each other. A hidden frame keeps its last size: frames are laid over the terminal slot and hidden with `visibility`, never `display:none`, because a terminal that loads or resizes with no layout box would report a small size and shrink the child. A client of a different size still shrinks the child for everyone, so a terminal nobody is looking at goes once someone else shows that session:

- Each page tells the gateway which sessions it is showing (`ui/terminal/terminal-viewer.js`, [Terminal viewers](../api.md#terminal-viewers)). Showing means that the page is visible and that terminal is on screen, so the frames loaded ahead count as hidden, as does everything on a hidden page.
- The gateway closes a hidden terminal as soon as another viewer shows its session. It may connect again in the background once nobody else has shown the session for 5 minutes. A phone or tablet connects again only when it is shown. With no other viewer nothing is closed, so coming back to a page needs no reconnect.
- When the gateway can't tell (an older one, or the page's viewer socket is down), a hidden page drops its frames, its shell's frame and its own terminal instead (`ui/terminal/hidden-release.js`): after 30 seconds on a desktop, at once on a phone or tablet, whose background timers may freeze. It loads them again when shown.
- A phone keeps only the frame it shows and loads none ahead, because every kept frame would hold its child at the phone's width.
- The gateway pings each terminal websocket every 20 seconds (`TERMINAL_HEARTBEAT`). A browser that stops answering, such as a sleeping phone or a dropped network, is cut off, and ttyd ends its zellij client.

A terminal that is shown but not used goes **view-only**, so a narrow window left open doesn't keep the child narrow:

- It needs 5 minutes without a key, click, tap or scroll in that terminal (`viewers.IDLE`), and another viewer that shows the session and used it more recently. The one used last stays normal, so a single viewer never switches.
- The gateway swaps the ttyd connection behind the browser's open websocket from `zellij attach` to `zellij watch` (`gateway/terminal_relay.py`), which doesn't count towards the size. The frame doesn't reload, so it keeps its focus and click-to-type works as before.
- `zellij watch` sends the whole screen for every change, so the gateway passes on at most one drawing a second (`gateway/watch_pacer.py`). The watcher runs with `TERM=alacritty`, which makes Zellij mark where each drawing starts and ends. A drawing is dropped only when a newer one writes all of its rows again.
- The page draws the session's whole grid, scaled down to fit but never below half size. What still doesn't fit is cut off at the top and right, so the prompt stays in view. A "View only" label says so (`ui/terminal/view-only.js`).
- A key, tap or scroll brings the normal client back. The gateway holds the keys typed meanwhile and sends them in order. A click only wakes it, because its position would be wrong at the new size.
- With several tabs in a session, a view-only terminal shows the tab of the client that attached first, also when another client was used last (tried with two clients on 0.46.2).
- It needs Zellij 0.44 or later on the child's target (the helper's `watch` feature). On an older one nothing switches.

A smaller window that is in use, such as the child's full page in a narrow tab or a phone showing the terminal, still shrinks the child until it has been idle.

**Code.** The page is `app/web/pm-workspace/`, ES modules that `view.html` imports. `index.js` holds the stream, the selection and the phone tabs. `rail.js`, `child.js` (header, links, shell view, New child form), `needs.js`, `board.js`, `messages.js` and `prompt-cards.js` each draw one view. `frames.js` and `typing.js` hold the kept terminals and the typing lease. `state.js` holds the state they share. The pure, tested logic stays in `ui/session/workspace-model.js`. How a card is answered (section 7) is in `ui/session/prompt-answers.js`, which the desktop app uses too.

## 4. Data model

### Pending prompt (new)

One record per agent pane, stored next to the pane's status: `sessions/<s>/agents/<pane>.prompt.json`. It is written by the status hook under the session lock and removed when the prompt resolves.

```jsonc
{
  "id": "0-17",                 // "<pane>-<seq>": seq is a per-pane counter in agents/<pane>.seq, never reused
  "agent": "claude",            // claude | codex
  "type": "plan",               // question | plan | permission | trust | input
  "created_at": 1764460000.1,
  "agent_session_id": "ddfd9719-…",
  "tool_use_id": "toolu_01HM…", // from the PreToolUse that preceded it; "" when unknown
  "source": "hook",             // hook | screen | daemon
  "status": "pending",          // pending | answering (claimed by one answer request)
  "lease_until": 1764460010.1,  // answering only; a lapsed lease reads as pending
  "template": "claude/2.1.358", // the dialog templates the choices come from
  "question": {                 // type=question: AskUserQuestion tool_input, verbatim structure
    "questions": [{"question": "…", "header": "…", "multiSelect": false,
                   "options": [{"label": "…", "description": "…"}]}]},
  "context": "The invoices table has 2M rows…",  // the agent's last assistant text before the prompt, from transcript_path, ≤2 KiB
  "plan": {"text": "…", "path": "…/plans/x.md"},            // type=plan, text capped at 64 KiB
  "trust": {"path": "/work/billing"},                        // type=trust: the folder to trust
  "permission": {"tool": "Bash", "summary": "Create probe-file.txt",
                 "input": {"command": "touch probe-file.txt"},   // capped preview, 4 KiB
                 "suggestions": [{"type": "setMode", "mode": "acceptEdits"}]},
  "choices": [                  // what the card offers; keys are resolved at delivery time
    {"id": "yes", "label": "Yes"}, {"id": "always", "label": "Yes, and always allow …"},
    {"id": "no", "label": "No"}, {"id": "no_note", "label": "No, and tell Claude what to do", "text": true}]
}
```

`input` prompts from hooks are not stored. They are derived: an agent whose state is `idle` or `done`, with no record, is "waiting for input". The one stored `input` record is a Codex thread that its daemon reports as `waitingOnUserInput` (`source: "daemon"`, type only).

Only files named `<pane>.json` in `agents/` are pane status records. The prompt record sits next to `<pane>.seq` and `<pane>.tool.json`, the tools started since the last `PostToolUse`.

### Tree node (API view, computed)

```jsonc
{
  "name": "billing-api", "uid": "9a2e…", "title": "", "parent": "pm-billing", "parent_gone": false,  // uid: tells a session from a later one with its name
  "depth": 1, "children": ["…"], "environment": "workers", "connection": "connected",
  "state": "waiting",                                 // aggregate, as today
  "agents": [{"pane": "0", "agent": "claude", "state": "waiting", "since": 1764460000,
              "version": "2.1.358",                 // "" until the transcript names it
              "signals": {"todos": {"done": 2, "total": 5}, "checkpoints": [/* … */]}}],  // null when none; see docs/reference/hooks.md#signals
  "prompts": [/* Prompt records above, one per waiting pane */],
  "unread": 1, "last_activity_at": 1764460100,
  "branch": "feat/invoice-retry",
  "model": {"id": "claude-opus-5-5", "via": "Claude plan"},  // latest usage, else the launch model; via: the provider's label, "Claude plan", "Codex plan" or "Pi login"; null when unknown or no agent
  "ports": [{"port": 3000, "address": "127.0.0.1", "pid": 4123, "command": "node server.js"}],  // null when unknown, see below
  "usage": {"context": 123456, "ttl": 300, "last_at": "2026-01-01T00:00:00Z"},  // null until a Claude, Codex or Pi agent has replied; Codex adds agent and window; Pi adds agent, recorded cost and billing; see docs/guide/usage.md
  "pr": {"ref": "acme/billing#41", "url": "…", "state": "OPEN", "draft": false,
         "review": "REVIEW_REQUIRED", "checks": "PENDING", "failed": [], "mergeable": "MERGEABLE",
         "issue": {"ref": "acme/billing#12", "url": "…"}, "updated_at": 1764460050,
         "lifecycle": "ready"},  // draft|ready|checks_failed|changes_requested|approved|merge_ready|merged|closed
  "work_item": {"provider": "github", "key": "acme/billing#12", "title": "Retry failed invoices",
                "state": "OPEN", "url": "…",        // provider-neutral: github or jira
                "links": [{"type": "blocked_by", "key": "acme/billing#3"}],  // blocks|blocked_by|relates; absent when none
                "parent": {"provider": "github", "key": "acme/billing#1", "title": "…", "url": "…"}},  // its epic; absent when none
  "todo": {"done": 3, "total": 7},                    // the todo widget's items; {"done": 0, "total": 0} when empty
  "needs_open": 1, "blockers": 0,                      // open Needs-me items; todo items in state blocked
  "widget_revs": {"needs": 4, "todo": 9, "journal": 12, "notes": "…"},  // see configuration.md, Session widget state
  "attention": {"level": "needs", "reason": "pr_ready", "ref": "acme/billing#41", "since": 1764460050, "rev": 3,
                "workflow": "ticket", "steps": [{"id": "plan", "state": "done"}, /* … */]},  // see attention.md
  "rollup": {"needs": 2, "check": 1, "unreaped": 0},  // a PM's descendants; null for a session with no children
  "ended_at": null                                    // set for entries in the "Ended" list
}
```

`ports` lists the TCP sockets that the session's processes listen on, on loopback or on every address (`devbox/agents/listen_ports.py`): at most 20, lowest port first. It is not the session entry's `port`, which is the session's ttyd. A process belongs to the session named in its inherited `ZELLIJ_SESSION_NAME`, so a server that daemonized stays listed. Left out: sockets that `ttyd`, Zellij or the scanning gateway or helper also hold, and commands run by a shared Codex daemon, whose environment names another session. A server left running by an ended session shows on a later session with the same name. `command` has recognised secrets removed, best effort, and is cut at 200 characters. `[]` means the session listens on nothing. `null` means unknown: a macOS host or target, a helper without the `ports` feature, or an unreachable session.

### PR status cache (new, written by the PR watcher)

`<state>/pr-status.json` maps each session name to its PR summary (the `pr` object above). The watcher already fetches these PRs every minute. The query gains `isDraft`, `reviewDecision`, `mergeable` and `closingIssuesReferences(first: 1)`, whose issue brings its `blocking`, `blockedBy` and sub-issue `parent` (the work item's epic). The UI reads only this file, so page views never add GitHub calls.

### History index (written on kill)

`Runtime.kill` moves a session's folder to `<state>/sessions/.archive/<name>-<ns>` and appends one line for it to `<state>/history.jsonl` (`devbox.store.history`). The gateway's start indexes, in the background, every archive folder that has no line yet, from its `meta.json` and event log, so a rebuild never adds a folder twice. Scratch shells are not indexed. The index keeps the newest 5000 entries; the archive folders stay. Requests read the index, never the archive.

```jsonc
{"archive": "api-auth-1767614400123456789", "uid": "…", "name": "api-auth", "kind": "worker",  // pm|worker
 "parent": "pm-web", "parent_uid": "…", "started_at": 1767600000.0, "ended_at": 1767614400.1,
 "work_item": {"provider": "github", "key": "acme/web#212", "title": "…", "parent": {…}},
 "prs": [{"ref": "acme/web#231", "state": "merged"}],             // the watcher's lifecycle, "" when unknown
 "epic": {"provider": "github", "key": "acme/web#120", "title": "…", "url": "…"}}  // null when none
```

- A worker's `epic` is its work item's `parent`. A PM works the epic itself, so a PM's own work item is its epic.
- A session that another entry names as its parent counts as a PM, even when its children were moved elsewhere before it ended.
- `predecessor` (added when the index is read) is the uid of the PM this one took over from: from `devbox succeed` (`successions.json`), else the last PM on the same epic that had ended before this one started.
- `started_at` is the earlier of the session's last start on this gateway and its first event.

`GET /api/history?range=7d|30d|all&q=&epic=` returns `{range, total, truncated, epics: [{epic, pms: [{pm, sessions: [Entry]}]}]}`. Epics come in the order of their newest ending, and the group with no epic comes last. `pm` is the PM's own entry, `{uid, name, live: true}` for a PM that is still running, or `null`. `q` matches the name, the work item's key and title, the epic and the PR refs, ignoring case. `epic` matches an epic key. At most 500 entries come back, newest first (`truncated` says when more matched).

### Membership fields (meta, extended)

```jsonc
{ "parent": "pm-billing:0",           // unchanged format
  "kind": "",                         // new: "" for a normal session, "shell" for a scratch shell
  "parent_uid": "4f1c…",              // new: the parent's session uid at link time
  "uid": "9a2e…" }                    // new: random id given to every session at creation
```

Today a link names a session only by name. If a PM ends and a new session later takes its name, the old PM's children would silently become the new session's children. The link is valid only when `parent_uid` matches the parent's current `uid`. Otherwise the child is shown as "parent gone". Links without a uid, created before this change, are stamped once if the parent is running, and marked "parent gone" otherwise (section 14).

### Event log (new)

`sessions/<s>/events.jsonl`, append-only. It rotates at 1 MiB, keeping one previous file. It is written under the session lock.

```jsonc
{"at": 1764460123.4, "type": "user_action", "actor": "user", "via": "pm:pm-billing",
 "viewer": "user@example.com",           // Access identity when available, else "token" or "proxy"
 "target": "billing-api:0", "prompt_id": "0-17", "prompt_type": "plan",
 "action": "answer", "choice": "yes_manual", "text": null,
 "result": "delivered"}                  // delivered | stale | failed:<reason>
{"at": …, "type": "membership", "actor": "billing-api", "action": "adopt", "parent": "pm-billing"}
{"at": …, "type": "child_ended", "child": "billing-docs", "pr": "acme/billing#43"}
```

Payloads are summaries, never raw hook JSON. Free text the user typed is stored, capped at 2 KiB, because it is the user's own words and the point of the audit. A later activity timeline reads the same file.

## 5. API and events

Every route below uses the existing HTTP auth. The **user-action** routes are additionally dashboard-only (see section 7).

| Method and path | Purpose |
|---|---|
| `GET /api/sessions/{pm}/tree?depth=2` | A snapshot of the PM and its subtree: `{rev, root, nodes: {name: Node}, ended: [Node]}` |
| `GET /api/sessions/{pm}/tree/events` | Server-sent events, described below |
| `GET /api/events` | Server-sent events for every session on the gateway, for native clients (see below) |
| `GET /api/history?range=7d\|30d\|all&q=&epic=` | Ended sessions from the history index, grouped by epic and then PM (see History index) |
| `POST /api/sessions/{s}/prompts/{id}/answer` | **User action.** Body: `{"choice": "yes"}`, `{"answers": {"<question>": "<label>"}}`, `{"choice": "no_note", "text": "…"}` or `{"text": "…"}` for idle input. Returns `200 {"result": "delivered"}`, `409 {"error": "stale", "prompt": <current or null>, "reason", "typed": [...]}` or `423 {"error": "busy"}` (another answer holds the claim) |
| `POST /api/sessions/{s}/input` | **User action.** Types one line into an idle agent, the same as answering an `input` prompt. Refused unless the agent is idle or done |
| `POST /api/sessions/{s}/messages` | **User action.** `{to_pane?, kind, body, urgency?}` sends a devbox message with sender `{"session": "user"}` |
| `GET /api/sessions/{s}/messages?with={pm}` | The thread between two sessions, from both inboxes, read only. `with=user` adds gateway notices; an ended sender with messages still reads; `?threads=1` lists ended senders |
| `GET /api/messages/edges` | Counts of agent messages between running sessions, by uid: `{edges: [{from_uid, to_uid, count, last_at}]}`, no text (the graph's Messages chip) |
| `POST /api/sessions/{s}/adopt` | **User action.** `{parent}` links `s` under `parent` |
| `POST /api/sessions/{s}/detach` | **User action.** Clears the link |
| `POST /api/sessions/{s}/succeed` | `devbox succeed`: hand `s` over to a new session that takes its children (section 9) |
| `GET /api/sessions/{s}/events?type=user_action` | Read the event log |

Agent-side CLI, over the socket or relay:

- `devbox adopt --parent PM` is run *in the child* and links itself. `devbox adopt CHILD` run by a PM files an adoption *request* that the user confirms in the PM page.
- `devbox detach [CHILD]`: a child detaches itself, or a parent detaches its own child.
- `devbox events [--type T]`: read the current session's event log.

There is no agent-side command to send as the user. The one agent-side answer is opt-in: while `pm.approve_child_plans` is on, `devbox prompts answer CHILD PROMPT_ID --choice yes_auto|yes_manual|feedback` lets an ancestor answer a descendant's plan prompt (the `prompt-answer` operation). The gateway checks the setting, the ancestry and the prompt type, then runs the same delivery as the dashboard. The audit records the PM as `actor` with `via: delegated`.

### Server-sent events

```
event: snapshot
data: {"rev": 41, "root": "pm-billing", "nodes": {...}, "ended": [...]}

event: patch
data: {"rev": 42, "nodes": {"billing-api": {...whole node...}, "billing-old": null}}

event: action
data: {"target": "billing-api:0", "prompt_id": "0-17", "result": "delivered", "via": "pm:pm-billing"}

: ping            (comment line every 25 s)
```

- A patch replaces whole nodes. `null` removes one, which then moves to `ended`.
- `rev` is one counter for all sessions and increases by one with each change, so a stream's patches can skip numbers but never go back. A client that reconnects with `Last-Event-ID: <rev>` gets a fresh snapshot. Snapshots are small (10 nodes is a few KiB), so no replay buffer is kept.
- An `action` event tells other open tabs that a prompt was answered, so their cards close before the next status change arrives.

`GET /api/events` is the same stream with no root, for native clients such as a desktop app. The snapshot is `{rev, nodes}`, with every session's node flat (no `depth`, no `root`, no `ended`). A patch has the same shape, and `null` means the session ended. The stream also carries:

```
event: link
data: {"session": "billing-api", "id": "3f2c…", "created_at": 1767614400.2}

event: attention
data: {"session": "billing-api", "level": "needs", "reason": "plan", "at": 1767614405.0, "prompt_id": "0-17", "prompt_type": "plan", "pm": "pm-billing"}
```

- `link`: an agent queued a link for the viewer (`devbox-open --target local`). The URL is left out. The client claims it with `POST /api/sessions/{s}/links/claim`, as the session viewer does.
- `attention`: a session entered the `needs` [attention](attention.md) level and stayed there for 5 s. `ref` is present when the cause names something; `prompt_id`, `prompt_type` and `pm` appear only when `reason` is `prompt`, `question` or `plan` and there is a prompt record. A finished session is not announced. It is sent whether or not ntfy is configured, and it ignores server quiet hours, because the client applies its own. It carries no prompt text and no message body.
- Gateway-wide streams and PM pages share the 64-stream cap. The 65th stream gets `503 {"error": "Too many open streams"}`.

**Why SSE and not a WebSocket:** traffic is one-way, from server to page. Writes are ordinary POSTs that already pass the CSRF and Origin checks. The browser's `EventSource` reconnects on its own. SSE goes through reverse proxies and Cloudflare as a plain streaming response: `Cache-Control: no-store` and `X-Accel-Buffering: no`, with a heartbeat shorter than the usual 100-second idle timeout.

### Remote helper RPC additions (helper features)

The helper protocol stays at 2. The helper's `hello` reply gains a `features` list naming what it adds within that protocol. A gateway one release older ignores the list, and a newer gateway uses a feature only when the helper names it.

- `prompts`: in `snapshot`, each agent carries its pane's pending prompt record as `agents[i].prompt`.
- `branch`: in `snapshot`, each session's state gains `branch`.
- `ports`: in `snapshot`, each session's state gains `ports`, the tree node's list. Linux targets only.
- `answer {session, prompt_id, answer}` runs the guarded delivery (section 6) on the target, next to Zellij, and returns `delivered`, `stale` or `busy`.
- `input {session, pane, text}` delivers idle input with the same guards.
- The target resolves the keys from the answer itself, against its own screen, so the gateway never sends raw keystrokes.

Each of `answer` and `input` is a feature of the same name, sent only to a helper that names it. A helper without these features still works, but shows "waiting" with no prompt detail, and answering is disabled with "update the target helper".

## 6. Pending prompts: capture and answer

### What each agent tells us

Every hook event and what devbox registers is in [the hook index](../reference/hooks.md).

Observed on Claude Code 2.1.289 with a hook that saved every payload (**verified**):

| Prompt | Hook sequence | Structure available | On screen | Answer keys | Resolved by |
|---|---|---|---|---|---|
| Permission (for example Bash) | `PreToolUse` (has `tool_use_id`) → `PermissionRequest` (`tool_name`, `tool_input`, `permission_suggestions`, **no** `tool_use_id`) → `Notification` `permission_prompt` | the tool, its full input and the suggested rules | "Do you want to proceed? 1. Yes / 2. Yes, and always allow … / 3. No" | the digit alone selects, no Enter needed (`1` verified). Deny with a note: Down to the "No" row, Tab, the text (it replaces the row label), Enter (verified) | `PostToolUse` with the same `tool_use_id` (verified). A plain "No" fires **no hook at all**, not even `Stop` (verified), so delivery removes the record itself after typing it. A note is followed by the agent's next `PreToolUse` (verified) |
| Question (`AskUserQuestion`) | `PreToolUse` → `PermissionRequest` → `Notification` `permission_prompt` | `questions[]` with `question`, `header`, `options[{label, description}]` and `multiSelect` | header, question, numbered options, then "Type something." and "Chat about this" | the option digit (`2` verified) | `PostToolUse`, whose `tool_response.answers` maps each question to the chosen label (verified) |
| Plan approval (`ExitPlanMode`) | `PreToolUse` → `PermissionRequest` → `Notification` `permission_prompt` ("…needs your approval for the plan") | `tool_input.plan` (full text) and `tool_input.planFilePath` | "1. Yes, and use auto mode / 2. Yes, manually approve edits / 3. Tell Claude what to change" (choice 1 reads "Yes, auto-accept edits" where auto mode isn't available; both are matched) | the digit; for 3, the feedback text (it replaces the row label on screen) and Enter (verified) | `PostToolUse` on approval. On feedback **no** `PostToolUse` or `Stop` fires; the next `PreToolUse` (the revised plan's) clears it (verified). Registering `PostToolUseFailure` would clear it sooner (unverified) |
| Folder trust | **no hook fires** while the dialog shows; `SessionStart` comes only after it is accepted (verified) | none | "Quick safety check … ❯ No, exit / Yes, I trust this folder", rows without digits; the cursor **defaults to "No, exit"** (verified) | Down, then Enter (verified) | `SessionStart` |
| Question with several `questions[]` and multi-select | same as a question | same structure | a tab bar ("← ☐ Fruits ☐ Size ✔ Submit →"). On a multi-select tab each digit toggles its checkbox (`[✔]`) and stays on the tab; on a single-select tab the digit selects and moves on; Tab moves to the next question. The last tab, "Review your answers", lists every answer, then "1. Submit answers / 2. Cancel". Sequence: per tab, the digits, then Tab; on the review tab, check that every listed answer matches, then `1` (verified). A multi-select that is the only question has no review tab: the ticks are read again, Tab goes to its "Submit" row and Enter sends (verified on 2.1.358) | `PostToolUse` `tool_response.answers`: multi-select labels joined with ", " (verified) |
| "Type something" (free-text option) | same as a question | the option row after the last real option | its digit moves the cursor to the row, typed text replaces the row label on screen ("❯ 3. medium"), Enter confirms and moves on (verified) | the answer is the typed text verbatim (verified) |
| Idle input | `Stop` → state `done`, or `SessionStart` → `idle` | none | the empty prompt | text, then Enter (existing nudge path) | `UserPromptSubmit` |

Notes:
- File tools ask "Do you want to create *name*?" or "Do you want to make this edit to *name*?" instead of "Do you want to proceed?" (verified).
- `Notification` `permission_prompt` arrives about 6 seconds after `PermissionRequest` (verified), so the record is written on `PermissionRequest`.
- Text typed while a dialog is open goes to the dialog, and Enter confirms its highlighted row (verified). Delivery therefore checks the screen before every step, not only the first.
- The options in the plan-approval and permission dialogs depend on the agent's mode and settings. For example, extra modes are offered when they are enabled, and the "always allow" text names a directory or command prefix. The card's choice list is a template per agent version, and delivery confirms the exact label on screen before pressing its digit (below).
- `prompt_id` in Claude payloads identifies the *user turn*, not the dialog, so it can't be the prompt id.
- The Claude Code documentation describes a `PermissionRequest` decision output (`hookSpecificOutput.decision.behavior: allow|deny`, plus `updatedInput`). It does not document whether the terminal dialog waits for the hook, or the hook's maximum timeout (**unverified**).
- The documentation lists `tool_use_id` for `PermissionRequest`, but 2.1.289 and 2.1.358 didn't send it, so the capture takes it from the preceding `PreToolUse` in the same pane.

**Codex** (**unverified** beyond what devbox already reads):
- The hook input schemas embedded in the Codex 0.160 binary (verified from the binary, not from a live session) give `PermissionRequest` the fields `session_id`, `turn_id`, `transcript_path`, `cwd`, `model`, `permission_mode`, `tool_name` and `tool_input`. It has no `tool_use_id` and no suggestions, so the capture takes the id from the preceding `PreToolUse`, as for Claude. Codex has no `Notification` event. A live payload is still to be recorded.
- The approval dialog's labels in the same binary are "Would you like to run the following command?" (or "… make the following edits?") with "Yes, just this once", "Yes, and don't ask again …" and "No, and tell Codex what to do differently". Their order and keys are unverified, so delivery presses only the digit shown next to the chosen label.
- The app-server thread status gives `waitingOnApproval` and `waitingOnUserInput` (read today, verified in use). That is enough for a "waiting: approval" card with the command taken from the hook payload if present, or a "waiting: input" card.
- Codex approval keys (expected to be `y`, `a` and `n`, or numbered choices) must be confirmed on screen per version.
- The app-server protocol answers approvals only to the client that owns the turn, so a second, read-only client can't answer them (**unverified**). Keystrokes are the answer path for Codex too.

### Capture

The status hook gains one step: after recording the state, it updates the pane's prompt record.

- `PreToolUse` remembers `tool_use_id`, `tool_name` and `tool_input` in a small "last tool" slot, and clears any prompt left from before.
- `PermissionRequest` (or a `Notification` `permission_prompt` with no `PermissionRequest` before it):
  - Writes a record: `type` is `question` for AskUserQuestion, `plan` for ExitPlanMode, and `permission` otherwise.
  - Takes `tool_use_id` from the last-tool slot when the tool name matches.
  - Assigns `id = <pane>-<seq+1>`.
- `PostToolUse`, `UserPromptSubmit`, `Stop`, `SessionEnd` and `Interrupt` delete the record.
- Codex: the same events. When the daemon flags `waitingOnApproval` or `waitingOnUserInput` and there is no record, the status pass writes a `source: "daemon"` record with only the type.
- Folder trust, for spawned sessions only:
  - The trigger is no hook from the child within 15 seconds of spawn. The check repeats every 2 seconds for up to 2 minutes.
  - The process that started the agent (the server, or the helper on a remote target) dumps the agent pane's screen and matches the trust dialog's text. It then writes a `trust` record with `source: "screen"` and the folder path.
  - This rarely happens now that worktrees inherit trust from their repository, but it must not leave a child silently stuck.

Hooks must stay fast and must never fail the agent. The prompt step is one small file write under the lock the hook already takes.

### Delivery: only to the same prompt

An answer request names the prompt id. Delivery runs where Zellij runs: in the server for local sessions, in the helper for remote ones.

1. **Claim**:
   - Take the session lock.
   - Read the pane's prompt record. If it is missing, or its `id` differs, return **stale** with the current prompt.
   - If it is `answering`, return **busy**.
   - Otherwise set `status: answering` with a 10-second lease, then release the lock.
2. **Look**:
   - Focus the pane (attaching a short-lived client if none is attached, as the message nudge does today) and dump its screen.
   - Check the **dialog signature** for the type: "Do you want to proceed?" for permission, the question header and text for a question, "Would you like to proceed?" for a plan, "Quick safety check" for trust, an empty input box for idle input.
   - A question must match in full, and so must every option on screen. It is read from the dialog itself, not from the transcript above it. Line breaks and the bars Claude draws beside a wrapped question don't count.
   - When a short terminal cuts off the top of a question or review ("↑ 13 more lines"), scroll up with Page Up, check the whole dialog, and scroll back down before typing. A dialog that can't be read in full is refused.
   - Check that the label of the chosen choice is on screen next to the digit the server is about to press.
   - When a short terminal hides that choice, move the cursor with Down and then Up until its row shows. The dialog is checked before each move, and the label is then read beside its digit as usual. The arrows never toggle a checkbox. The cursor also leaves the "Type something" row this way, because a digit typed there goes in as text.
   - In a multi-select, read every option's checkbox and press only the digits of those that differ from the answer. One may have been ticked in the terminal before.
   - On a mismatch, clear the lease and return **stale**, with `typed` listing what earlier steps already typed.
3. **Type** the keys: a digit, the arrow keys plus Enter, or, for text, the characters with newlines folded, then Enter.
4. **Release**: leave the record in `answering`. The next hook (PostToolUse, Stop and so on) deletes it. If no hook arrives within the lease, the record goes back to `pending`, so the card reappears instead of hanging. Write the audit event with the result.

A stale answer can't reach a later prompt:
- The id check rejects an answer to a prompt that was resolved, for example one the user answered in the terminal.
- The claim rejects a second tab or a double tap.
- The screen check rejects the window where the record is current but the screen already moved on, because the hook for the next state hasn't run yet.
- The digits are single keystrokes, and a wrong screen is never typed into.

**Zellij limits (verified on 0.41.2 and 0.46.2):** without a pane id, `write-chars`, `write` and `dump-screen` act only on the focused pane of one attached client: a fixed one on 0.41.2, the last one to press a key on 0.46.2. 0.41.2 has no pane-id option. The delivery therefore moves focus to the target pane, as the nudge already does, and makes sure that the client Zellij acts through is the one that moved. A user who is watching that child's terminal sees focus jump to the agent pane. That is acceptable for an answer they just gave. The image's 0.46.2 has `--pane-id` on these actions, which would remove the focus step (**unverified**). devbox doesn't use it yet, because a remote target may still run an older Zellij. `dump-screen` takes its file as `--path` from 0.44 and as a plain argument before that, so the delivery checks the version on the target.

### Rejected alternatives

- **Answer through a blocking hook decision.** A `PermissionRequest` hook could wait for the dashboard and return `allow` or `deny`. While it waits, though, the terminal user can't answer: the dialog doesn't show until the hook returns (inferred, unverified). The hook timeout would also bound how long a prompt can stay open. Keystrokes keep the terminal and the page equal, and whoever answers first wins. Hook decisions may come back as an option later, for policies that are decided instantly (for example delegated control).
- **Screen scraping as the main source.** It is fragile across versions and themes, and loses structure such as option descriptions and multi-select. Here it is used only to *confirm* a dialog before typing, and to detect the one dialog with no hook (folder trust).
- **Plan files only.** The plan text arrives in `ExitPlanMode`'s `tool_input.plan`, and the plan file path comes with it. Reading files would add nothing, and it doesn't work across a remote boundary.

## 7. Acting as the user: security model

### Actions that count as the user

| Action | Confirmation | Notes |
|---|---|---|
| Answer a question (choose options) | Single-select: tap the option row (one tap, like the digit in the terminal). Multi-select: tick rows, then **Next**. Several questions: one card with a step per question and a **Review** step that submits them all at once, mirroring the terminal's review tab. "Type something": the row expands into a text box; Enter sends, Shift+Enter adds a line (lines are joined with spaces on delivery) | One card per prompt id, never one per question |
| Permission: allow once | One tap. The full command or input is always shown expanded above the button | — |
| Permission: always allow (option 2) | A confirm dialog that names the rule being added ("always allow Bash `npm install:*` in this project") | It changes the child's settings for the rest of its life |
| Permission: deny, or deny with a note | One tap; with a note, Send | — |
| Plan: approve (manual edits) | Disabled until the plan was scrolled to the end, then a confirm | — |
| Plan: approve with auto-accept edits, or any mode that skips later prompts | As above, plus a second confirm that names the mode | — |
| Plan: send feedback | Send, with non-empty text | — |
| Folder trust: trust | A confirm that shows the folder path | — |
| Idle input / send as user / message as user | Send | Typed text goes to an idle agent only |
| Adopt, detach | A confirm that names both sessions | — |

The page never sends keystrokes the user didn't choose. "Answer all similar prompts" doesn't exist: each prompt is answered on its own.

### Agents can't trigger these actions

- **Routes:** user-action routes call `_dashboard_only()`. They are refused on the Unix socket, which is the agents' path, and they need an `Origin` header that matches the host, a JSON body, and the listener's auth.
- **Relay and MCP:** neither the helper relay's operation list nor the MCP server exposes any of them. A test asserts that the relay's and MCP's operation lists don't contain them.
- **Sender:** messages from the user carry the reserved sender `user`. `user` can't be used as a session name: `valid_name` refuses it for new sessions and for spawn. `user` is also a sender that only the dashboard route can stamp. The agent-side trust note says that a message from `user` *is* from the user, unlike peer messages.
- **Rendering:** agent-written text (plan text, questions, options, commands) is rendered as text, never HTML. Plans render as Markdown through a sanitizer that drops raw HTML and links that aren't http(s). An agent can make a card *say* anything, so a card can't be trusted to describe its own effect. The confirmation names what will happen, built from server-side data (the type, the choice and the rule from `permission_suggestions`), not from agent text.
- **Spoofed prompts, local sessions:** an agent can run the hook script itself and write a fake prompt record, but the hook takes the session and pane from its own environment, so the record lands on the agent's own pane. The screen check refuses to type unless the real dialog is shown.
- **Spoofed prompts, remote targets:** agents there run as the same Unix user as the helper's store, so they can write *any* pane's prompt file on that target directly. Here the record is not trusted at all: **the screen check is the real guard.** Delivery types only when the target pane's screen shows the dialog that matches the record's type, with the chosen label next to the key. A forged record can at most make the user's click answer a real dialog with the option the user picked.
- **Helper RPC:** the remote helper accepts `answer` and `input` only in `rpc` mode. That mode reads JSON lines from the stdin of the process the gateway started over its own transport (`kubectl exec` or `ssh`). The request queue that agents' CLI and MCP write to (`requests/*.json`, relayed in `snapshot`) never carries them: the gateway relays only the operations in `Runtime.operation`, which doesn't list them, and the helper refuses them in queued requests. Limit: an agent on the target shares the helper's uid and could start its own `remote.py rpc` and call `answer`. That gives it nothing new, because it can already run `zellij action write-chars` against its own runtime. The boundary that matters is that no path lets an agent make the *gateway* act as the user.

### The boundary's limit, stated plainly

The HTTP check is a real boundary only when agents can't present the user's credentials. That holds when sessions run on a **separate runtime**: a workers pod or an ssh target. There, agents never see the gateway's token file or the user's Access cookie, and a request straight to the gateway gets 401 under Access.

It does *not* hold for sessions running in the gateway's own environment (`local`). The server and those agents share a Unix user, so an agent can read the access token file and call the HTTP API as the user. Today that already allows any dashboard action. This design adds two mitigations:

- `DEVBOX_USER_ACTIONS=access-only` accepts user actions only on a listener whose auth is not a readable token, meaning Cloudflare Access or an upstream proxy. The token listener can still view but not act. This is the recommended setting with Access.
- In every mode, a user action whose **target** is a `local` session on a gateway that also runs remote sessions is shown with a "local session" warning. Deployments that keep agents in a separate runtime lose nothing.

The audit log is the backstop: every user action records the listener's policy and the viewer identity.

### Audit

Every user action appends a `user_action` event to the **target** session's event log, and a copy to the PM's log when the action came from a PM page. Stale and busy results are logged too. The child pane shows the last ten actions. `devbox events --type user_action` lists them, as does `GET …/events`. Nothing in the log comes from raw hook payloads.

## 8. Transport and cost

**Today:**
- Each open view polls its own status every 2 seconds.
- Every status call walks `/proc` (`agent_process.processes()`) and may query the Codex daemon.
- The notifier computes every connected session's status again every 2 seconds.

A PM page built on the same pattern would poll each child: 10 children × 0.5 requests per second × 3 open tabs is 15 status computations a second, each one a full `/proc` walk. Remote children are cheaper, because their status is already cached from the per-second `snapshot`.

**Proposed: one status hub.**
- A `StatusHub` in the server computes every session's status **once per second**, in the existing poll loop and on a worker thread.
- It caches the results with a per-session hash.
- The notifier, the existing `/status` route, the dashboard list and the SSE streams all read the cache.

The cost no longer depends on the number of tabs or children:
- one `/proc` walk per second, plus a read of each session's prompt records
- one unread-count pass per local session per second (directory listings of small inboxes)
- for each SSE subscriber, a hash comparison of its subtree's nodes; a patch is sent only when a node changed

For each tab, an SSE stream is one idle HTTP response plus a few hundred bytes per change. Browsers allow about six HTTP/1.1 connections per host. Over HTTP/2, which the usual TLS front ends speak, SSE streams share one connection. Over plain HTTP/1.1, several PM tabs plus their terminal WebSockets can hit the per-host limit, and `docs/reference/configuration.md` should say so.

PR data adds no calls: the watcher's one search per minute fills the cache. A per-session branch name is read from the status hub's existing cwd details (local), or from the helper snapshot (remote).

## 9. Membership: adopt, detach, parent gone

- **Spawned children** are linked as today, and also get `parent_uid`.
- **Adopt** (for sessions started by hand, by `kubectl exec`, or under another PM):
  - *From the child:* `devbox adopt --parent PM` links the calling session. It only gives the parent power over the caller itself, so it needs no confirmation.
  - *From the PM:* `devbox adopt CHILD` files a membership request. The PM page shows a card ("billing-hotfix asks to join pm-billing" or "pm-billing wants to adopt billing-hotfix") with Accept and Decline. A link gives the parent `kill` and `wait` rights over the child, so the user decides.
  - *From the UI:* the dashboard card and the PM rail have **Adopt…**, which picks a session, or a PM. It is a user action.
  - Refused: cycles (a session can't be linked under one of its own descendants), adopting yourself, and going over the spawn limit (adopted children count toward it).
- **Detach**:
  - The child or the parent may detach over the socket. Detaching only removes power.
  - The user may detach from the UI.
  - Detaching writes a membership event to both logs.
  - A detached session keeps running and shows at the top level of the dashboard.
- **Move** between PMs is a detach followed by an adopt, done in one step from the UI.
- **Parent gone:** when a parent ends, its children's links no longer resolve (the name is missing, or the `parent_uid` doesn't match).
  - They appear on the dashboard under "Parent ended", with **Adopt…**.
  - `devbox msg send --to parent` fails with "parent pm-billing has ended; ask the user to adopt this session or use devbox adopt".
  - The PR watcher's "notify the parent" step is skipped.
- **Succession** (`devbox succeed`, the `succeed` operation; `runtime/succession.py`): a session hands itself over to a fresh successor.
  - The successor starts with the old session's parent link (or at the top level), environment, directory and agent, past the spawn limit, since the old session's ending frees its place. Its first prompt is a hand-off document built on the gateway: the status block, each child's state, work item and PR, open Needs-me items and the caller's notes.
  - Every live child is linked under the successor at once, without its consent: the parent being replaced is the one asking, and it already has `kill` and `wait` rights over the child. Each move logs `membership` with `action=reparented`, `via=succession`.
  - The succession is recorded in `<state>/successions.json`, pinned to both uids. While the old name is not live, `--to OLD`, `/view/OLD` and the API's 404 for OLD resolve to the successor, following a chain; a later session reusing a name stops the chain there.
  - The old session ends when the successor's status shows an agent, or after a timeout (180 s by default). Its kill hands open Needs-me items and unread messages (its local inbox, the gateway's queue for its target, and the helper's inbox on a remote target) to the successor instead of the nearest ancestor. If the successor ends first, the old session keeps running and gets a `blocker` message.
- **Ended children:**
  - When a child ends, a `child_ended` event goes to the parent's log, with the child's last state and PR.
  - The rail's **Ended (n)** section lists the last 24 hours from those events, with the final PR state. That is the record of "what did this PM finish today".
- **Nested children:**
  - The tree endpoint returns two levels by default. Deeper levels come on expand (`depth=…`).
  - A collapsed grandchild group still contributes to the prompt count and the aggregate state, so a waiting grandchild is never hidden.
  - A grandchild's prompt can be answered from the PM page. The audit records `via` as the PM.

## 10. Remote-target children

Children may run on a remote target, such as a separate workers pod or an ssh host, and the PM may sit on the gateway or on the same target.

- **Status and prompts:** the target's hooks write prompt records into the helper's own store. The per-second `snapshot` already carries status and unread counts, and gains `prompts` and `branch`. The status hub merges remote snapshots with local status, so the tree endpoint can't tell local from remote.
- **Answers:** the server forwards a user action to the helper's `answer` RPC, which runs the same claim, look and type steps next to the target's Zellij. The prompt id check happens where the record lives, so a gateway with stale data can't type into the wrong prompt. While the target is unreachable, answering returns 503 "target offline". It is never queued, because a queued answer is stale by definition.
- **Messages as the user** reuse the router, which already queues for offline targets.
- **PRs:** the watcher already maps remote sessions by view URL or by the helper's `checkout` report.
- **Version skew:** the gateway and the targets may upgrade separately, in either order. The additions keep protocol 2 and are announced as `hello` features: `snapshot` fields and new operations only. A new helper works under a gateway one release older, which ignores the features and the extra fields. An older helper under a new gateway names no features, so it shows "waiting" without prompt detail and is never sent `answer` or `input`.
- **No per-tick work on the target:** `snapshot` only reads what hooks already wrote. The branch is recorded by hooks, not by a `git` call each second. The stream fan-out and the PR cache live on the gateway.
- **Membership fields** (`uid`, `parent_uid`) are written on the gateway and reach the target through the existing `meta.json` mirror, so helper-side readers see the same links.
- **Terminals:** the embedded and full-terminal views use the session's existing terminal proxy, which already attaches to remote Zellij.

## 11. Coordination in code, not in tokens

A PM agent today spends tokens on bookkeeping: it runs `gh` to see where PRs stand, reads its inbox, and reacts to messages typed into its pane. The workspace moves that bookkeeping into devbox code. The PM agent spends tokens only on decisions: approve this plan, what feedback to give, fix or escalate a failing check.

- **Code owns PR state.** The PR watcher becomes the source of truth for each child's PR lifecycle. It reads `isDraft`, the check rollup, `reviewDecision` and `mergeable` from its existing once-a-minute search, and from GitHub webhooks where the deployment can receive them (phase 4). Neither the PM nor the children run `gh` to find out where a PR stands.
- **Draft and ready are the contract.** Children open PRs as drafts, and the spawn guidance says so. Marking a PR ready means "done from my side". The watcher computes one `lifecycle` state per PR:
  - the main path: `draft → ready → approved → merge_ready → merged`
  - `checks_failed` and `changes_requested` lead back to work
  - `merge_ready` means ready, required checks green, approved (or no review required) and mergeable

  The rail badge, the child header and the digest all use this one state.
- **Merging in code, opt-in.** Each PM session has a merge policy:
  - `off`, the default
  - `auto-merge`: enable GitHub auto-merge when the PR is ready
  - `merge-when-ready`: merge with the repository's default method once `merge_ready`
  - `merge-on-pm-ok`: the same, and only after the PM OK'd the head commit (`devbox merge-ok`). The OK is kept in `pr-approvals.json`, since GitHub lets no login approve its own PR, and the merge is bound to that commit with `--match-head-commit`

  It is set from the PM page as a user action, audited, and never settable by an agent. Branch protection still applies. A merge produces the existing merged message, so the post-merge flow starts the same way.
- **Events pushed to the PM as a digest.** PR transitions, children finishing or ending, new prompts and membership changes are written to the event log. The PM agent receives them as **one compact digest message** (`kind: update`), batched over the existing nudge window, for example "billing-api#41 checks failed · billing-ui#42 merge-ready · billing-docs#43 merged · billing-ui waiting on a permission". It never gets one message per event, and it never polls. The digest is factual and states what happened, not what to do. Only decisions wake the PM at once; finished children and PRs to merge by hand are rolled up and timed against the PM's prompt cache, and other news rides along in the next wake ([What wakes the PM](../guide/pm-workspace.md#what-wakes-the-pm)). The per-merge `done` message to the parent is replaced by the digest; the child keeps its `github` merged message.
- **Hooks are sensors only.** Hooks keep recording prompts and state, because that structure exists only there. Apart from the message delivery that already exists, they don't inject instructions into an agent's context.

## 12. Work items: issues now, Jira later

Each session has at most one **work item**: `{provider, key, title, state, url}`. It is set by `devbox spawn --issue`, by adopt, or from the UI, or parsed from the branch name (`feat/12-…`) or from the PR's closing reference. It is stored in `meta.json` and reaches remote targets through the meta mirror. GitHub issues are the first provider, and their title and state come from the PR watcher's existing query (`closingIssuesReferences`), so no new polling is added. Jira, or any other tracker, is a second provider behind the same interface (a lookup by key, cached, refreshed with the watcher's cycle). Adding a provider needs no UI change. The rail and the child header show the work item next to the PR badge.

Only an explicit item (`devbox spawn --issue`, adopt, the UI) is stored in `meta.json`. Otherwise the tree derives it when it builds a node, from the PR's closing reference and then from the branch name, so nothing is written back and nothing new is polled. A stored GitHub item for the same issue as the PR's closing reference takes its title and state from the PR. Jira is the second provider, on when `[jira] base_url` is configured ([configuration](../guide/work-items.md#jira-work-items)): a key such as `ACME-123` comes from `spawn --issue`, the PR title or the branch, after the GitHub sources, and its title and state come from a cached lookup by key that the watcher's cycle refreshes, never from the tree build. The code is `app/devbox/store/work_items.py`.

## 13. Phasing

**Phase 0: verification**, inside the capture ticket.
- Record Codex PermissionRequest payloads and approval keys.
- Record the Claude plan-feedback flow.
- Confirm the dialog signatures on the Claude and Codex versions the image pins.
- Keep the fixtures as test data.

**Phase 1: an MVP the user can live in**
1. Status hub, tree endpoint and SSE stream (local and remote, with the helper's `prompts` and `branch` features).
2. Prompt capture for Claude (question, plan, permission) and Codex (permission and input, from the hook plus the daemon), with idle input derived from state.
3. Event log and user-action audit.
4. Answering from the page: guarded delivery, the confirmation tiers, the reserved `user` sender for idle input.
5. Folder-trust detection by screen for spawned children (part of prompt capture, since spawn already hits it).
6. Workspace rail and child pane: live status, prompt cards, open full terminal and back, the child's terminal kept connected and read-only until clicked, shown by default, nested children collapsed, a responsive prompt queue that works on a phone.
7. PR, CI and review badges from the watcher cache.

**Phase 2: complete the workspace**
- The PM-to-child message thread, and sending as the user to a child, the PM or all children.
- Adopt and detach (UI and CLI), parent uid, parent gone, the ended-children list.
- A mobile layout with a bottom tab bar, a full-screen plan review and one-handed actions.
- PM-aware push notifications: "billing-api needs a plan approval", deep-linked to `/view/<pm>?child=…&prompt=…`, still with no prompt text by default.
- PR lifecycle state, the draft/ready contract, the opt-in merge policy and the PM event digest (section 11).
- Work items with the GitHub issue provider (section 12).

**Phase 3: later**
- An activity timeline over the event log.
- Todo progress in the rail.
- Claude subagents and background jobs as rows.
- Delegated control: agents answering prompts for the user under explicit grants, calling the same answer primitive and audit.

**Phase 4 and beyond: future plans**
- A Jira work-item provider, and others behind the same interface.
- GitHub webhooks in place of polling where the deployment can receive them.
- PM policies in code: rules the user approves for auto-answering low-risk permission prompts (for example read-only commands in the child's worktree), with everything else escalated to the user. This builds on delegated control and the audit log.
- Cross-PM views: several PMs and their trees on one dashboard, with one prompt queue across them.
- A daily summary per PM from the event log: what merged, what is blocked, what is waiting on the user.

## 14. Behaviour and edge cases

**Typing collisions.** Three things can type into a child's pane: the user typing in the live terminal, a prompt answer, and a message nudge. Nudges go only to idle agents, which is exactly when the user is likely to be typing. Rules:
- While the user types into a child's terminal, the server holds that child as **user-typing**. Each tab holds the lease under its own id, and any number of tabs may hold it at once, so a second tab is never refused. The page takes it on the first key or tap, renews it at most every 5 seconds while keys keep coming, and releases it after 10 seconds without a key, on blur, on a switch to another child and when the page goes away. The server's lease lasts 15 seconds (`TYPING_LEASE`), so a page that dies lets it lapse by itself. The timing lives in `typingLease` in `app/web/ui/terminal/typing-lease-model.js`.
- For a remote target the gateway mirrors the lease to the helper in each `snapshot` request (the `typing` helper feature, as the longest-lived holder's remaining seconds so clock skew does not matter), because the helper runs that child's nudges. Each answer or input request carries the lease as of that moment too, so a lease the tab released just before it answered can't make the helper refuse it.
- During the lease, message nudges to that child are deferred (the message still lands in the inbox and is nudged after the lease ends), and the answer route returns `423 busy` with `reason: "user typing"`.
- A session whose agent handed its CI wait to `devbox wait-ci` carries `ci_wait: {ref, since, sha}` (its oldest pending wait, or `null`) on the node, in `/api/sessions` and in `/status`. The rail row, child header, session card and top bar show it as "Waiting on CI" with the PR or commit and the time waited; it clears on the status tick after the wait ends.
- A session holding for another PR (`devbox watch pr REPO#N --until merged`) or session (`devbox watch child`) carries `waiting_on: {ref, kind, since}` (its oldest such watch, or `null`) and `holding: true` while it has any active wait or watch. The attention reason `waiting_on` (level `ontrack`) shows "Waiting on #N", linking to the PR, and clears when the watch ends or is cancelled. A holding session is not reported stalled or unreaped.
- The tree stream carries the lease as `typing: true` and `typing_by` (the holder ids) on the node. Prompt cards for that child pause in every tab that does not hold the lease itself.
- A prompt answer holds the same lock for its claim, look and type steps, so a nudge never lands between a digit and its Enter.

**What the PM agent knows about prompts.**
- The PM agent can read its children's pending prompts (`devbox prompts [--child NAME]`, read-only over the socket and MCP), so it can advise the user or tell a child what to do. It can never answer them: the answer routes stay user actions (section 7).
- The digest reports new prompts and how each one ended: "billing-api: user answered the permission prompt (Allow once)", "billing-ui: plan approved by the user", or "billing-docs: prompt cleared in the terminal". Answer text the user typed is not repeated in the digest; the PM sees only that an answer was given and the chosen option's label.
- When a child asks its PM a question by message and is also blocked on a prompt, the digest lists both, so the PM doesn't wait on a child that is waiting on the user.

**Existing sessions on upgrade.**
- A session created before this change gets a `uid` the first time the server loads its meta.
- A link without `parent_uid` is stamped once with the parent's current `uid` if the parent is running at that moment. If the parent is not running, the link is marked "parent gone" instead of being stamped, so a later session that reuses the name never inherits it.
- Remote targets get the stamped meta through the existing meta mirror. No data migration step is needed beyond this.

**Scratch shells.**
- A shell lives as long as its PM: killing the PM kills its shells after the same confirm that lists them. Shells are never shown as "parent gone".
- After a server restart, shells are restored like any other session (same name and working directory; scrollback is not kept).

## 15. Risks and open questions

- **Dialog drift.** Agent updates change dialog text and option order. The screen check turns drift into a refused answer instead of a wrong one. The templates live in one module with recorded fixtures per version, and CI checks the pinned versions.
- **Focus jumps.** Delivery moves the focused pane in the target session (section 6). `--pane-id` in Zellij 0.44 and later could end this for targets that have it.
- **Embedded terminal sizing.** The kept terminal frames are Zellij clients. A full view in a smaller window, or a phone showing the terminal, shrinks the child for every viewer while it is shown (section 3). Hidden pages and dead sockets no longer hold a client. A per-client size would need Zellij support.
- **Gateway-local agents** can act as the user while the token is readable (section 7). `DEVBOX_USER_ACTIONS=access-only` is the mitigation, and separate runtimes are the real fix.
- **Hook decisions** may become attractive if the terminal turns out to show the dialog while a `PermissionRequest` hook is still running. That would allow structured answers with no keystrokes. Measure before relying on it.
- **Recommendation:** offer "approve plan with auto-accept edits" and "always allow" on a phone too, behind the second confirmation. Leaving them off would force the user back to a desktop for the most common PM decision, and the confirmation names the mode or rule being granted.
