# Push notifications

## Push notifications

The tab title and icon show a session's status only while the tab is open. With ntfy configured, devbox also pushes a notification when:

- a session's agent is **waiting** for input (a permission prompt or question), or
- a session's agent is **done** after working for at least `DEVBOX_NOTIFY_DONE_AFTER`.

Set `DEVBOX_NTFY_URL` and `DEVBOX_NTFY_TOPIC` to enable it; leave the URL unset to turn it off. Subscribe to the topic in the ntfy app on your phone or desktop.

Behavior:

- The notification title is `<session>: waiting` or `<session>: done`, with a short fixed body. Prompt text, message bodies and file contents are never sent.
- When `DEVBOX_PUBLIC_URL` is set, tapping the notification opens `<DEVBOX_PUBLIC_URL>/view/<session>`.
- A state must hold for a few seconds before it is announced, and one session sends at most one notification every 30 seconds, so brief flips are ignored.
- Each waiting or done transition is announced once. A done that you have already acknowledged (by opening the session) is not announced.
- Sessions already waiting or done when the server starts are not announced.
- During quiet hours nothing is sent.
- Delivery failures are logged by session name and error type only; the token and topic never appear in logs.

Native clients get the same decisions as `attention` events on the gateway's event stream (`GET /api/events`), whether or not ntfy is configured. These events ignore `DEVBOX_NOTIFY_QUIET_HOURS`, because the client applies its own quiet hours. Like the push, they carry no prompt text or message body.
