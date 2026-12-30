# Control Devbox Desktop from scripts

The running app listens on a local socket. The `devbox-desktop` command asks it, and so can any program that writes a line of JSON to a Unix socket.

## What a script can't do

**A script can't act as you on a gateway.** The socket has no method that answers a prompt, types into an agent, sends a message, or ends or acknowledges a session.

Every process of your user can reach the socket, and an agent on this machine is one of them. With such a method, an agent could approve its own plan as you. This is the rule of [the PM workspace](../../docs/design/pm-workspace.md), section 7. In the app, the methods get only a list to read, and never the part that can act.

An agent that needs to write to another session uses `devbox msg`, which says who it is.

## The command

| Command | Does |
|---|---|
| `devbox-desktop` | Opens the app |
| `devbox-desktop system ping` | Tells the version of the app that runs |
| `devbox-desktop system capabilities` | Lists the methods it answers |
| `devbox-desktop gateway list` | Lists the gateways |
| `devbox-desktop session list [--gateway NAME]` | Lists the sessions, of one gateway or of all |
| `devbox-desktop notify --title TEXT [--body TEXT]` | Shows a notification |

- `--gateway` takes the gateway's name in the app or its id. When two have the same name, it asks for an id.
- `--json` prints the result as one line of JSON, or `{"error": …}` when the app refuses. Without it you get text, which can change: don't parse it.
- The exit code is 0 when it worked, 1 when the app refused or isn't running, and 2 when the command was written wrong.
- The command never starts the app.

## The socket

| System | Path |
|---|---|
| Linux | `$XDG_RUNTIME_DIR/dev.devbox.desktop/control.sock` |
| macOS | `~/Library/Application Support/dev.devbox.desktop/control.sock` |

- Only you can use it: the folder has mode 0700 and the socket 0600, and the app closes a connection from another user. There is no TCP port.
- Without `XDG_RUNTIME_DIR` there is no socket, because any other place is shared with other users.
- When two apps run, the first one has the socket. The other one says so on stderr and works without it.

## The protocol

This is version 1. A request is one line of JSON, and so is its answer. A connection takes any number of requests and answers them in order.

```
→ {"id": 1, "method": "session.list", "params": {"gateway": "0b6e…"}}
← {"id": 1, "ok": true, "result": {"sessions": [ … ]}}
→ {"id": 2, "method": "prompt.answer"}
← {"id": 2, "ok": false, "error": {"code": "unknown-method", "message": "unknown method: prompt.answer"}}
```

`id` can be any JSON and comes back as it was. `params` can be left out when none are needed. A param that the method doesn't know is refused.

| Method | Params | Result |
|---|---|---|
| `system.ping` | | `app` (its version), `protocol` |
| `system.capabilities` | | `app`, `protocol`, `methods` |
| `gateway.list` | | `gateways`: `id`, `label`, `status`, `version` |
| `session.list` | `gateway`: an id, or none for all | `sessions`, as below |
| `notify` | `title`, `body` | `shown`, and `reason` when it wasn't |

**A session** has `gateway`, `uid`, `name`, `title`, `state`, `level` and `reason` (how much it needs you, and why), `branch`, `prs` (`ref`, `url`, `title`, `state`, `draft`), `prompts` and `stale`. `gateway` and `uid` together name it: a later session can have the same name. `stale` means that the gateway is out of reach, and this is what it said last.

**A prompt** has `id`, `type`, `agent` and `created_at`, and not what it asks.

**`notify`** follows your quiet hours and what the system allows; `reason` then says why nothing was shown. The notification ends with "Sent by a script". A title has at most 100 characters and a body 500.

| Error code | Means |
|---|---|
| `bad-request` | The line is not a request, a param is wrong, or the line is longer than 64 KiB. After a line that is too long, the app closes the connection |
| `unknown-method` | This app has no such method |
| `not-found` | No gateway has this id |
| `busy` | 32 connections are open already |

The command adds `not-running` when it can't reach the app. New methods, fields and error codes can come within version 1, so ignore the ones you don't know.
