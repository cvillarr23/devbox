# Design: desktop app

Status: accepted (2026-12-29). This is the decision record for the desktop app epic (#264), from the spike in #265. The tickets under #264 build it; [`desktop/README.md`](../../desktop/README.md) says what works so far.

**Devbox Desktop** is a native client for one or more devbox gateways. It shows every session, opens their terminals side by side, and tells you when one needs you. It is a client only: sessions, agents and Zellij stay on the gateway and its targets.

## Decisions

| Topic | Decision |
|---|---|
| Toolkit | **Tauri 2** (2.13 or later in 2.x). A Rust core and the system's web view |
| Terminal | **xterm.js 6 with its WebGL renderer**, behind a `TerminalSurface` boundary |
| macOS drawing rate | WebKit's 60 fps preference is turned off through a private WebKit call, see [The WebKit switch](#the-webkit-switch) |
| UI | The dashboard's components and tokens from `app/web/ui`, with no build step |
| Code | This repository, a Cargo workspace in `desktop/`, released with `desktop-v*` tags |
| Names | App "Devbox Desktop", command `devbox-desktop` |
| Systems | macOS 15 or later on Apple Silicon. Linux x86_64 and aarch64 with WebKitGTK 4.1 (2.50 or later), as an AppImage, a `.deb` and an Arch `PKGBUILD`. No Windows |
| Sign-in | The access token on private networks, Cloudflare Access on public ones. No login of devbox's own |
| Signing | Local builds at first. A paid Apple Developer ID only when other people should install the app |

## ADR: GUI and terminal stack

### Toolkit: Tauri 2

Most of the app is text, cards and forms, which the dashboard already has as web components. Tauri reuses them and gives the network and the secrets to a Rust core. On macOS it met every limit that was measured, apart from the two left out of the choice (see [Measurements](#measurements)). When the Mac halves its drawing rate, as in Low Power Mode, typing passes only with the WebKit switch. Tauri 3 was an alpha at the time of the decision, so the app starts on 2.x.

### Terminal: xterm.js with WebGL

ttyd's page, which the dashboard embeds, draws with xterm.js too, so Zellij meets no second set of terminal quirks. The WebGL renderer is the default. The DOM renderer typed slightly faster on both Linux machines, but on the older laptop it took 217 ms at p95 while a file printed, over the limit of 100. It stays as the fallback where WebGL is missing. xterm.js 6 has no canvas renderer, so the DOM renderer was measured in its place.

### Repository: `desktop/` in this one

An API change and its client change land in one pull request, and the app can use `app/web/ui` directly. The app has its own workflow and its own tags, so a slow macOS queue does not hold up a gateway release.

### Minimum versions

macOS 15 and WebKitGTK 2.50 are the oldest versions the app was run on, in CI. The first aim was macOS 13 and any WebKitGTK 4.1, but GitHub has no Apple Silicon runner older than macOS 15, and Ubuntu 22.04 updates WebKitGTK to 2.50. To support an older version, run the app on it first, then lower `minimumSystemVersion` or the `.deb`'s dependency in `desktop/app/tauri.conf.json`.

### What was not chosen

- **Electron with the same page.** It was quicker at typing on both Linux machines, about equal to Tauri on the Mac at the full drawing rate, and needs no private call. It brings its own Chromium, which the app would have to keep patched with its own releases, and used more memory on the Mac (342 MB against 178 with eight idle panes). It is the fallback if a system's web view fails.
- **A native window (gpui and alacritty_terminal).** It used the least memory and took in raw output fastest. Every card, form, theme, text input method and accessibility feature would have to be built again on a toolkit that is before 1.0.
- **A mix: native terminals inside a Tauri window.** This was the plan if Tauri missed a limit on macOS. It did miss one while the Mac drew at half rate, and the switch fixed that. The mix stays possible behind `TerminalSurface`, and it was not built or measured.

## How it fits together

```mermaid
flowchart LR
  subgraph app[Devbox Desktop]
    subgraph view[Web view: draws only]
      ui[Sidebar, cards, widgets]
      term[TerminalSurface: xterm.js]
      screen[Browser pane: noVNC]
    end
    subgraph core[Rust core: network and secrets]
      client[devbox-client crate]
      state[State of every gateway]
      os[Notifications, badge, clipboard, menu bar item]
    end
    ui <--> state
    term <-->|terminal bytes| client
    screen <-->|screen bytes| client
    client --> state
    state --> os
    client --> keychain[(OS keychain)]
  end
  client <-->|REST, events, viewers, terminals| g1[Gateway A]
  client <-->|REST, events, viewers, terminals| g2[Gateway B]
```

- **The Rust core owns every connection and every secret.** The page never sees a token, and its CSP lets it reach no remote address.
- **`devbox-client`** has no GUI code. It speaks [the HTTP API](../api.md), and the app and the tests share it.
- **Scripts ask the running app,** over a [local socket](../../desktop/docs/control.md) that only the user can reach. An agent can reach it too, so it has no method that acts as the user: no answer to a prompt, no input for an agent and no message.
- **One failure stays small.** Each gateway has its own connections, and each fails and recovers on its own. Sessions are keyed by gateway and session uid, so equal names never mix.
- **Terminal bytes go through Tauri's messages.** A local socket between the core and the page was tried and made no useful difference.
- **The Browser pane's bytes take the same way.** The page draws the gateway's browser with a noVNC of its own, and the core relays the VNC bytes. The gateway's noVNC page in a second web view was not chosen: that view would need the token or a cookie, would call the gateway itself, and would draw over the app's dialogs. noVNC draws images and cursors from `data:` addresses, so the CSP allows those for images. They reach no remote address.
- **`TerminalSurface`** is the only thing the rest of the app knows about a terminal: open, write bytes, resize, focus, send input and copy. A native renderer can replace xterm.js behind it.

### Rules for the terminal

These come from the prototype and from the gateway's contract.

- **Address.** A terminal belongs to one session, known by its uid. Open it at the address [the HTTP API](../api.md#terminal-websocket) gives for that session, never one the app worked out earlier from a slot or port: a port can pass to another session, and typing would go there. Where the API still addresses a terminal by slot, read the session's current entry and check its uid before every connect and reconnect.
- **Ended or replaced is final.** When the gateway says so, or the session's uid is gone from its list, stop reconnecting and say it in the pane. Reconnect only after other closes.
- **Flow control.** Send ttyd's pause (`2`) when the renderer falls behind and resume (`3`) when it has caught up. Without it a flood outruns the page.
- **Hidden terminals.** Follow [Terminal viewers](../api.md#terminal-viewers): report which terminals are shown, keep hidden ones connected, and let go when the gateway closes one. A viewer reports at most 16 terminals, so the app keeps at most 16 connected and drops the least recently shown. With a gateway that lacks `terminal-viewers`, close a hidden terminal after a short delay.
- **Idle terminals.** Follow [View-only terminals](../api.md#view-only-terminals). The page must handle the `ESC ]7075` sequences and scale the grid.
- **Returning.** Show the last image at once and replace it when the live screen arrives.
- **Sizes.** Never send the size of a hidden pane, or 0×0.
- **Clipboard.** Zellij copies with OSC 52. Accept writes, pass them to the clipboard through the Rust core, and refuse reads (`?`), or a program in a session could read the user's clipboard. On Linux copy is also Ctrl+Shift+C. On macOS set `macOptionClickForcesSelection`, so Option selects text while Zellij has the mouse.
- **Widths.** Load xterm.js's Unicode 11 addon. Without it emoji overlap the next character.
- **Retina.** The macOS bundle sets `NSHighResolutionCapable`.

### The WebKit switch

WebKit draws pages at about 60 frames a second by default, even on a 120 Hz display. It halves the rate in some conditions, such as Low Power Mode or a hot machine. The time between frames on the test Mac:

| | Low Power Mode off (run 4) | Half rate (run 3) |
|---|---|---|
| Plain Tauri | 17 ms; typing 9 ms at p95, pass | 33 ms; typing 21 ms, **miss** |
| With the switch | 8 ms; typing 8 ms, pass | 17 ms; typing 8 ms, pass |

Low Power Mode was very probably on in run 3: every rate is half of run 4's, and the battery was low. The kit did not record it.

So the app does not need the switch in normal use, where it only makes motion smoother. It needs it to keep typing within the limit at half rate. The preference is called `PreferPageRenderingUpdatesNear60FPSEnabled` and has no public API. The app turns it off through `+[WKPreferences _features]` and `-[WKPreferences _setEnabled:forFeature:]`.

- **Check first.** Ask `respondsToSelector` before each call and look the feature up by name. If either is missing, leave it. The app then only draws more slowly.
- **Not for the App Store,** which refuses private calls. The app is not planned for it.
- **Notice when it stops working.** The app logs whether WebKit had the switch, and the time between frames.
- **Keep echo honest.** Don't draw outside the frame callback to improve the number: the screen would not show the key any sooner.

## Using the gateway

### Opening screen and sidebar

The app opens on an Overview of every project on every gateway. The sidebar pins **Needs you** over the session tree, oldest first across all gateways. You answer a prompt in its session, on a card above the terminal; a setting turns the card off.

Levels and reasons come from the `attention` block of `GET /api/events` ([Attention](attention.md)). The app does not work them out again.

- **Badge:** the number of sessions at `needs`, as in the web title.
- **Notifications:** one each time a session enters `needs`, with fixed text (session, reason, gateway). A click opens the prompt. A notification never approves or denies anything. `check` stays inside the app.
- **Offline gateways:** the rows stay, greyed, with the time they were last seen. They do not count.
- **Focus** never moves by itself, also not after a reconnect.
- **Links from agents** (`devbox-open`) open in the user's own browser, never in a web view of the app. The core claims a link on the gateway before it opens it, so it opens once also with the dashboard on the same session. While the app's window doesn't have the focus, it leaves a new link to a dashboard that does for a moment, because the link belongs where the user is. It checks the address itself, and the page asks for a link by id, never by address.
- **The gateway's browser** is one screen for everybody who uses that gateway, so a gateway has at most one Browser pane, and only the user starts or stops it there. A hidden pane keeps its connection. Its clipboard is not joined to the user's, because any page in it could then read or replace what the user copied.
- **Closing the window** keeps the app running with a menu bar item. GNOME has none by default, so it gets notifications only.

### Sign-in

You sign in once per gateway. The secret lives only in the OS keychain.

- **Token:** pasted once. It lasts until it is changed on the gateway.
- **Cloudflare Access:** through the normal browser, because Google refuses to sign people in inside an embedded web view. The app makes a key pair for this one sign-in and opens a page on the gateway. You sign in, compare a code and approve. The gateway encrypts a token to the app's key. When Access ends the login (24 hours by default), that gateway's group offers "Sign in again".

The Access page does not exist yet. It is #831, with a security review. Until then the app says that it can't sign in to such a gateway.

If a gateway refuses to act for a token (`DEVBOX_USER_ACTIONS=access-only`), the app shows prompts and says why it can't answer them.

### Keychain and updates

macOS ties a keychain item to the exact build that stored it, unless the build has an Apple team identity. An updated build was refused both with ad hoc signing and with a self-made certificate. Until the app has an Apple identity, macOS asks once per saved sign-in after each update. A free Apple Development certificate may avoid this; it was not measured.

Don't store the item through `/usr/bin/security` to avoid the question: any program of the user could then read it the same way.

### Keyboard and commands

One table in `desktop/app/ui/palette/commands.js` names every command, its default chord on macOS and Linux, and the action the window runs. The layout, sidebar and settings modules keep only keys local to their widget (arrows on a focused row, Escape in a dialog). A window-level capture listener matches the effective keymap; when nothing matches, it leaves the event untouched so the terminal keeps it. Ctrl+C, Ctrl+R and Escape have no default binding. A bound command still consumes its key when it cannot act in the current context.

`keymap.toml` sits next to `gateways.toml`. The Rust core reads its `bindings` table as strings and reports a missing file, unreadable file or non-string entry; the page knows the command ids and chord grammar and validates them there. `keymap.toml` is read-only to the app. A command id or chord that cannot be used is named in Settings and the default stays; a chord that collides with another command's default is refused unless that command is rebound in the same file; a chord the terminal normally needs is accepted with a warning. Settings has a Reload button that re-reads the file, and the shortcuts help sheet and Settings list the active bindings.

The command palette fuzzy-searches commands and sessions together, including the row actions that have no key of their own and the pane's messages toggle. A session is matched by its title, name and gateway, never its random uid. The session switcher searches all gateways and ranks sessions that need you first, then the most recent activity; with a query, match score comes first and waiting and recent activity break ties. Enter opens in the focused pane; Cmd+Enter (Ctrl+Enter off macOS) opens in a split to the right. Both are modal listboxes with arrow-key selection and return focus when they close.

## Measurements

The limits were fixed before the first run, and stayed the same for the repeats. A miss on macOS ruled the toolkit out; a miss only on Linux would pick a fallback for Linux. "Not measured" means just that.

Two rows were left out of the choice:

- **Returning to a detached terminal.** Most of the time is the gateway's and the same for every toolkit (#786).
- **The update check.** It is about signing.

The machines:

- **Mac:** Apple M3 Pro, macOS 26.7, built-in 120 Hz display (an external monitor in run 1).
- **Linux desktop:** Ryzen 5 5600X, AMD GPU, Wayland, WebKitGTK 2.54.
- **Linux laptop:** Core i5-8250U, integrated GPU, X11, WebKitGTK 2.52.

"Dashboard" is ttyd's page as the dashboard uses it, in Chromium 156. Versions: Tauri 2.13.1, Electron 45.8.2, gpui 0.3.0, alacritty_terminal 0.26.0. Every key in these runs arrived.

### macOS

Typing and the flood are from run 3, at half the drawing rate, against a gateway on the same Mac, the middle of three rounds. The other rows are from run 1, over Wi-Fi and without the switch.

| Measure | Limit | Tauri with the switch | Tauri without | Native | Electron | Dashboard |
|---|---|---|---|---|---|---|
| Key to screen, p95 | dashboard + 10 ms, native + 16 ms | **8 ms, pass** | 21 ms, **miss** | 13.4 ms | 8.7 ms (run 2) | 7 ms |
| Key to screen while a 50 MB file prints, p95 | 100 ms | 19 ms, pass | 36 ms, pass | 34.2 ms | 11.6 ms (run 2) | 10.5 ms |
| Longest freeze in that time | 250 ms | 20 ms, pass | 36 ms, pass | 33 ms | 10 ms (run 2) | 10 ms |
| 200 MB straight to the renderer | finishes | not measured | 66.7 MB/s, pass | 160.6 MB/s | 84.6 MB/s | not measured |
| Eight idle panes | 3% of a core, 800 MB | not measured | 0.08%, 178 MB, pass | 0.02%, 96 MB | 0.39%, 342 MB | not measured |
| 20 background sessions add | 3% of a core, 500 MB | not measured | no load, 166 MB, pass | not measured | 0.07%, 38 MB | not measured |
| Wrong sizes in 20 resizes | 0 | not measured | 0, pass | not measured | 0 | not measured |
| Return to a detached terminal, p50 | 300 ms, left out | not measured | 565 ms, miss | not measured | 845 ms | not measured |

By hand in Tauri: copy, copy with Option held, paste and Option as Meta work, and emoji and the Powerline symbol draw whole. The lines between Zellij's panes draw unbroken in a screenshot. The outer frame was missing because the prototype's gateway had Zellij settings from before devbox asked for full frames. The box in the prototype's own sample text was not confirmed, so #273 checks it. **Japanese input was not measured.**

The build with the switch was also marked as made with the macOS 26 SDK. That mark alone changed nothing (33 ms between frames); the switch alone gave the same 17 ms.

All four Mac runs, key to screen at p95 and then during the flood:

| Run | Dashboard | Tauri without | Tauri with | Native | Electron |
|---|---|---|---|---|---|
| 1, gateway over Wi-Fi | 53.9 / 151.9 ms | 22 / 115 ms | not built | 54.1 / 107.6 ms | 56.6 / 116.5 ms |
| 2, gateway on the Mac | 7.7 / 10.3 ms | 21 / 36 ms | not built | 12.0 / 34.8 ms | 8.7 / 11.6 ms |
| 3, gateway on the Mac, half rate | 7 / 10.5 ms | 21 / 36 ms | 8 / 19 ms | 13.4 / 34.2 ms | not measured |
| 4, gateway on the Mac, Low Power Mode off | 7.3 / 10.4 ms | 9 / 19 ms | 8 / 11 ms | 11.8 / 9.6 ms | not measured |

Run 1 does not settle typing or the flood. The network alone took between 22 and 44 ms at p95 from one candidate to the next, and all of them went over the flood limit except Tauri's DOM renderer (68 ms). The dashboard did not finish the flood within the time allowed. In run 2 Tauri missed typing in all three rounds, which led to the switch. Run 4 is a single round, made to see the effect of Low Power Mode.

### Linux

Through a gateway on the local network, one round. The Tauri and Electron columns use WebGL. An earlier run on each machine is not shown: the gateway was busy with other work at the time, so both were repeated with the same limits.

**Desktop, Wayland**

| Measure | Tauri | Tauri, DOM renderer | Native | Electron | Dashboard |
|---|---|---|---|---|---|
| Key to screen, p95 | 31 ms, pass | 27 ms | 25 ms | 22.8 ms | 22.3 ms |
| While a file prints, p95 | 47 ms, pass | 49 ms | 60.1 ms | 54.2 ms | 48.2 ms |
| Longest freeze | 17 ms, pass | 18 ms | 16 ms | 7 ms | 7 ms |
| 200 MB to the renderer | 67.1 MB/s, pass | 47.9 MB/s | 120.3 MB/s | 65.4 MB/s | not measured |
| Eight idle panes | 0.03%, 412 MB, pass | 0.1%, 420 MB | 0%, 154 MB | 0.2%, 413 MB | not measured |
| 20 background sessions add | no load, 60 MB, pass | not measured | not measured | 0.1%, 33 MB | not measured |
| Wrong sizes in 20 resizes | 0, pass | 0 | not measured | 0 | not measured |
| Return to a terminal, p50 | 526 ms, miss | 523 ms | not measured | 507 ms | not measured |

**Laptop, X11**

| Measure | Tauri | Tauri, DOM renderer | Native | Electron | Dashboard |
|---|---|---|---|---|---|
| Key to screen, p95 | 55 ms, **miss by 5** | 47 ms | 47.3 ms | 42.6 ms | 39.9 ms |
| While a file prints, p95 | 91 ms, pass | 217 ms, miss | 95.8 ms | 68.9 ms | 65.6 ms |
| Longest freeze | 59 ms, pass | 127 ms | 50 ms | 17 ms | 33 ms |
| 200 MB to the renderer | 7.4 MB/s, pass | 5.5 MB/s | 28.9 MB/s | 11.2 MB/s | not measured |
| Eight idle panes | 0.2%, 292 MB, pass | 0.2%, 280 MB | 0.86%, 122 MB | 1.29%, 324 MB | not measured |
| 20 background sessions add | 0.73%, 60 MB, pass | not measured | not measured | 0.73%, 36 MB | not measured |
| Wrong sizes in 20 resizes | 0, pass | 0 | not measured | 0 | not measured |
| Return to a terminal, p50 | 659 ms, miss | 712 ms | not measured | 605 ms | not measured |

By hand in Tauri: paste and symbols work on both, and Alt as Meta on the laptop. Copy failed on the laptop because the prototype had no shortcut for it. With Ctrl+Shift+C added it worked in CI. Alt as Meta on the desktop, and Japanese input on both, were not measured.

The gateway and the network alone took 499 ms of the 526 on the desktop, and about 600 of the 659 on the laptop.

### Not measured at all

- The route through Cloudflare.
- Ligatures.
- Japanese input. The prototype's tester does not use it.
- Eight idle panes with the switch on, which could use more power.
- A Linux machine with an NVIDIA GPU.

## Accepted risks

| Risk | What we do about it |
|---|---|
| A macOS update removes the WebKit switch | The app skips it. Typing stays within the limit except at half rate. If that bothers people, a native renderer behind `TerminalSurface`, or Electron |
| The switch costs battery | #273 measures eight idle panes with it on, against the same limits. If it misses them, leave it off in Low Power Mode or make it a setting |
| WebKitGTK is slow or draws badly on some Linux machines | The DOM renderer where WebGL is missing. After that the same page in Electron on Linux, or Tauri's Chromium runtime once it is stable |
| Typing on older Linux laptops is over the limit | Accepted: 5 ms. The same fallback if people notice it |
| Japanese or other composed input fails in a web view | Not known to work. #273 tries it, but it holds nothing up. xterm.js handles input methods in the page, so a fix would be there |
| The Access sign-in fails its security review | Tokens ship first. Gateways that accept only Access wait |
| macOS asks for the keychain after each update | Accepted for now. A Developer ID ends it; a free certificate may |
| Returning to a terminal that let go is slow | The last image shows at once, hidden terminals stay connected, and #786 shortens the gateway's part |
| An older gateway lacks a feature | The app reads `features` from `GET /api/info`, hides what is missing and names the version that adds it |
| Zellij on an old target freezes in a flood | Seen once in CI on macOS with 0.41.2, and not in the runs with 0.46. devbox now ships 0.46.2 |

## The prototype

It lived on the branch `spike/265-desktop-prototype`, which was never merged and is deleted once the tickets carry what they need from it. It made its own sessions, measured, and removed them again. No code from it is meant to be reused.
