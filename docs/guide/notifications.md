# Push notifications

## Push notifications

Every dashboard page's title and icon carry the number of sessions that need you, for example `(3) devbox`, and a session page's icon also shows that session's own status. While devbox is open in a background tab, the browser shows a notification each time a session enters Needs you, once you have allowed notifications (the session page's Agents widget has the switch). The notification names the session and the reason, and clicking it opens that session. One notification shows per session, however many tabs are open. All the tabs of a browser share one event stream (a shared worker); a browser without shared workers keeps one stream per tab. With ntfy configured, devbox also pushes a notification when a session **enters Needs you**, its most urgent [attention](../design/attention.md) level. That happens when a prompt or question is waiting, a PR is ready for you, CI failed, a todo is blocked, the agent is stuck, or a workflow step waits on you. Done, stalled and the other Check soon reasons never notify.

Set `DEVBOX_NTFY_URL` and `DEVBOX_NTFY_TOPIC` to enable it; leave the URL unset to turn it off. Subscribe to the topic in the ntfy app on your phone or desktop.

Behavior:

- The title names the session and the reason, for example `api-auth needs a plan approval` or `api-auth: PR ready for review`. The body is a short fixed text. Prompt text, message bodies and file contents are never sent.
- When `DEVBOX_PUBLIC_URL` is set, tapping the notification opens `<DEVBOX_PUBLIC_URL>/view/<session>`. For a child's prompt, it opens its PM's page at that prompt.
- Needs you must hold for a few seconds before it is announced, so brief flips are ignored.
- Each entry into Needs you is announced once. A new cause while the session is already there (a second prompt) is not a new entry. A session that left Needs you and returns, for example when a snooze runs out or a new cause follows a dismissal, is announced again.
- Sessions already at Needs you when the server starts are not announced.
- During quiet hours nothing is sent.
- Delivery failures are logged by session name and error type only; the token and topic never appear in logs.

Native clients get the same decisions as `attention` events on the gateway's event stream (`GET /api/events`), whether or not ntfy is configured. These events ignore `DEVBOX_NOTIFY_QUIET_HOURS`, because the client applies its own quiet hours. Like the push, they carry no prompt text or message body. An event is `{session, level: "needs", reason, ref?, at}`; for a prompt it adds `prompt_id`, `prompt_type` and the `pm` whose page can answer it.
