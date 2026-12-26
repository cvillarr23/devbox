# Comms cost: method and baseline

How much of a devbox fleet's Claude usage goes to devbox comms (messages, wakes, CI and PR polling), and the numbers every comms change is measured against. `scripts/comms_cost.py` reads Claude Code transcripts and prints the buckets below. Each comms change that quotes an expected saving is re-measured with it after it merges.

## Running it

```sh
python scripts/comms_cost.py --since 2026-12-08 --until 2026-12-23 --exclude 574
```

| Option | Meaning |
|---|---|
| `--since YYYY-MM-DD` | First day to include (default 2026-12-08). |
| `--until YYYY-MM-DD` | Last day to include, through its end (default: no end). |
| `--exclude TEXT` | Skip transcripts whose path contains TEXT. Repeatable. Use it for sessions that measure the fleet itself. |
| `--role pm\|worker` | Report only that role. |
| `--root DIR` | Transcript root (default `~/.claude/projects`). |
| `--json` | Print the summaries as JSON. |

A transcript is in the window when its file was last written inside it. Sessions with fewer than 5 API calls are skipped. A session is a **PM** when it spawned a child (`devbox spawn`, `devbox-ticket` or `session_spawn`), a **worker** when its first prompt carries the spawn prompt's protocol line ("Your parent is `PM`.", or the older "You were spawned by devbox session" and "Your parent PM session is" wording), and is otherwise left out.

## Method

- Each API call is counted once, deduplicated by `message.id` (Claude Code writes one line per content block).
- A call is priced in API-equivalent USD with its own model's row of `PRICES` in `app/devbox/agents/usage.py`: input, 5-minute and 1-hour cache writes (1.25x and 2x input), cache reads (the model's read price, 0.05x input on Opus 5.5) and output. A Haiku 5.5 call is priced by its own prompt length. A write without a TTL split counts as a 1-hour write. A model the table doesn't know is priced as Opus 5.5.
- **Wake:** a call whose only new input is a devbox nudge (`N devbox message(s): run devbox-msg inbox --unread`), a devbox Stop block, or a hook-injected message block (it starts with the trust note).
- **Episode:** the calls from one input that isn't a tool result (a human prompt, a wake, a background task notice) up to the next one. The first call is the least a wake costs. The whole episode includes the work the agent then does.
- **Cold:** a call that wrote back more than half of its context, because its cache had expired.
- **Comms tool turn:** a call whose only new input is the result of a comms tool: `msg send/inbox/ack/who` (CLI or MCP); `devbox wait`, `wait-ci`, `prompts`, `events`, `status`; and, for PMs, `gh pr view|checks`, `gh run view|watch|list` and `until`/`while`/`sleep` loops.
- **Text in context:** comms skill bodies, injected messages, Stop blocks and the spawn prompt's protocol lines. It is priced at the write price once and at the read price on each later call, until a compaction or `/clear`. Tokens are estimated at 3.8 characters.

## Report lines

| Line | What it counts |
|---|---|
| `episodes <trigger>` | Episodes by what started them (`human`, `message`, `task`, `other`): count, first call and whole episode as a share of spend, calls per episode. |
| `calls reading a <tool> result` | Comms tool turns by bucket (`msg-tool`, `poll-devbox`, `poll-gh`): count and share of spend. |
| `comms content in context` | The text-in-context total and its five largest buckets. |
| `message wakes` | Wake episodes, the mean context at a wake, and read-and-stop wakes (the agent called no tool). |
| `cold-cache wakes` / `warm` | Wakes split by cold, with the share of spend and the mean cost of the first call. |
| `wake kinds`, `send kinds`, `tools` | The kinds of message that woke a session, the kinds it sent, and how often each comms tool ran. |

## Limits

- List prices are a proxy for usage-limit weight, not the bill.
- Patterns decide what is comms. A review's `gh pr view` counts as polling.
- Episode cost is an upper bound, because it includes work the agent would have done anyway. First-call cost is a lower bound.
- The window selects whole transcripts by when they were last written. A session still running after `--until` brings its later calls in, so a window is exact only once its sessions are finished. A re-run on the same day differs by the calls made since.

## Baseline: 2026-12-08 to 2026-12-23, `--exclude 574`

The figures are from the spike that built the script. They are the reference for each later change.

| Share of PM spend | First call | Whole episode |
|---|---|---|
| Human prompts (315 episodes) | 28.8% | 59.6% |
| Message wakes (438 episodes) | 12.5% | 31.9% |
| Task notices (95 episodes) | 1.3% | 8.0% |
| Other (13 episodes) | 0.2% | 0.5% |

| PM spend by comms bucket | Calls | Share |
|---|---|---|
| Calls reading a `gh` poll result | 701 | 8.8% |
| Calls reading a `msg` tool result | 499 | 6.3% |
| Calls reading a devbox poll result | 175 | 2.5% |
| Comms text in context | | 5.5% (`gh` polls 1.9%, injected messages 1.3%, devbox polls 1.1%, msg tools 0.8%, `devbox-ticket` skill 0.2%) |

| | PM | Worker |
|---|---|---|
| Sessions | 21 | 141 |
| API calls | 5,222 | 10,520 |
| Spend | $521 ($25 per session) | $648 ($5 per session) |
| Message-woken episodes (whole) | 31.9% | 17.6% |
| Message wakes, mean context | 282k tokens | 191k tokens |
| Read-and-stop wakes | 59 (1.9%) | 13 (0.1%) |
| Cold wakes | 18 (6.9%, $2.01 each) | 18 (1.6%, $0.59 each) |
| Warm wakes | 420 (5.5%, $0.07 each) | 216 (1.6%, $0.05 each) |
| Comms text in context | 5.5% | 0.5% |

What it says:

- Calls triggered only by comms are 30% of PM spend: wake first calls 12.5%, `gh` polling 8.8%, msg tool calls 6.3%, devbox polls 2.5%.
- Message-woken episodes are 31.9% of PM spend, and a PM's context at a wake is 282k tokens.
- A cold PM wake costs $2.01, a warm one $0.07. The 18 cold wakes are 6.9% of PM spend, against 5.5% for the 420 warm ones.
- Comms text in context is small: skill text is 0.2%.
- Workers spend little on comms: 4.3% on calls reading a `msg` tool result and 0.5% on devbox polls.

<details>
<summary>Full report output</summary>

```
== pm: 21 sessions, 5222 calls, $521 ($25 per session)
  episodes human      315   first call  28.8%   whole  59.6%   calls/episode 8.6
  episodes message    438   first call  12.5%   whole  31.9%   calls/episode 4.2
  episodes task        95   first call   1.3%   whole   8.0%   calls/episode 6.6
  episodes other       13   first call   0.2%   whole   0.5%   calls/episode 2.5
  calls reading a poll-gh     result   701     8.8%
  calls reading a msg-tool    result   499     6.3%
  calls reading a poll-devbox result   175     2.5%
  comms content in context:   5.5%  poll-gh 1.9%, msg-inject 1.3%, poll-devbox 1.1%, msg-tool 0.8%, skill:devbox-ticket 0.2%
  message wakes 438, mean context 282k tokens, read-and-stop 59 (1.9%)
  cold-cache wakes 18 (6.9%, $2.01 each), warm 420 (5.5%, $0.07 each)
  wake kinds [('update', 265), ('done', 221), ('question', 44), ('review', 15), ('?', 6), ('blocker', 6), ('github', 3), ('contract', 2)]
  tools [('gh pr/run status', 860), ('msg send', 300), ('wait-ci', 135), ('msg inbox', 116), ('until/while/sleep', 99), ('msg ack', 79), ('session_prompts', 55), ('msg_send', 54), ('session_kill', 47), ('notes_append', 43), ('msg who', 37), ('session_prompt_answer', 21), ('session_spawn', 13), ('skill post-merge', 9)]
  send kinds [('update', 167), ('review', 127), ('done', 26), ('github', 10), ('contract', 9), ('question', 7), ('?', 4), ('answer', 2)]

== worker: 141 sessions, 10520 calls, $648 ($5 per session)
  episodes human      324   first call   8.0%   whole  61.6%   calls/episode 20.4
  episodes task       186   first call   1.6%   whole  20.7%   calls/episode 11.0
  episodes message    234   first call   3.2%   whole  17.6%   calls/episode 7.9
  episodes other        2   first call   0.0%   whole   0.1%   calls/episode 6.5
  calls reading a msg-tool    result   563     4.3%
  calls reading a poll-devbox result    87     0.5%
  comms content in context:   0.5%  msg-tool 0.2%, skill:devbox-comms 0.1%, msg-inject 0.1%, spawn-protocol 0.1%, poll-devbox 0.0%
  message wakes 234, mean context 191k tokens, read-and-stop 13 (0.1%)
  cold-cache wakes 18 (1.6%, $0.59 each), warm 216 (1.6%, $0.05 each)
  wake kinds [('update', 114), ('review', 83), ('github', 25), ('contract', 21), ('question', 7), ('?', 3)]
  tools [('msg send', 428), ('wait-ci', 145), ('msg inbox', 101), ('msg ack', 45), ('msg_send', 29), ('skill devbox-comms', 21), ('msg who', 9), ('skill post-merge', 8), ('msg_inbox', 2), ('ci_wait', 1)]
  send kinds [('done', 211), ('update', 172), ('question', 50), ('contract', 11), ('blocker', 5), ('review', 4), ('note', 2), ('progress', 1)]
```

</details>

### Re-run on 2026-12-23

The same command, run on 2026-12-23 after the baseline, finds more sessions and calls, because sessions were still running: 22 PM sessions, 5,308 calls, $525; 144 workers, 10,559 calls, $650. The shares hold within 0.2 points. For example, PM message-woken episodes are 31.9% (first call 12.4%), `gh` polls 8.7%, msg tool calls 6.4%, devbox polls 2.5%, and 18 cold wakes at $2.01 each. To compare a later change with this baseline, compare shares and per-wake costs, not counts.

## Using it for a comms change

A change states its expected saving as a share of PM or worker spend, or as a cost per wake, in its acceptance. After it merges, run the command above with a window that starts after the release and compare the same lines. The window's shares move with the work in it, so compare the line the change targets. Run with the same `--exclude` and a closed window of finished sessions.
