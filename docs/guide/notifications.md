# Push notifications

## Push notifications

The tab title and icon show a session's status only while the tab is open. With ntfy configured, devbox also pushes a notification when a session **enters Needs you**, its most urgent [attention](../design/attention.md) level. That happens when a prompt or question is waiting, a PR is ready for you, CI failed, a todo is blocked, the agent is stuck, or a workflow step waits on you. Done, stalled and the other Check soon reasons never notify.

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
