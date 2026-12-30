# Devbox Desktop

The desktop client for devbox gateways: Tauri 2, the system's web view, and the dashboard's components from `app/web/ui`. No TypeScript and no bundler. So far it adds gateways, signs in to them, shows their sessions as a live tree (gateway, PM, children), opens on an Overview of every gateway, opens their terminals in tabs and splits, answers their prompts on cards, shows and sends their messages, shows each gateway's browser in a pane, has a Settings page and stays in the menu bar with its window closed; [the design record](../docs/design/desktop-app.md) says what it is for.

| Path | Holds |
|---|---|
| `app/` | The app: the Rust core, the Tauri configuration and the page in `ui/` |
| `app/ui/overview/` | The Overview page, its model, the sidebar row and the startup choice |
| `app/ui/sidebar/` | Needs you, the session tree and their keys |
| `app/ui/palette/` | The command table, keymap, dispatcher, command palette, session switcher and shortcuts help |
| `app/ui/terminal/` | The terminal pane. Only `surface.js` knows xterm.js, which comes from npm, and only `core.js` talks to the Rust core |
| `app/ui/prompts/` | The cards that answer prompts, above a session's terminal. The rules and confirmations are the dashboard's (`app/web/ui/session/prompt-answers.js`). Only `core.js` talks to the Rust core |
| `app/ui/messages/` | A session's messages, in the place of its terminal, and the line for an idle agent. Only `core.js` talks to the Rust core. |
| `app/ui/layout/` | The window's tabs, splits and panes: the layout as data and the operations on it, the file that keeps it, its keys and what draws it. Only `core.js` talks to the Rust core |
| `app/ui/settings/` | The Settings page and its sections (`sections.js` lists them) |
| `app/ui/attention/`, `app/src/attention*` | Notifications and the badge. The Rust side decides what to tell; the page reports the session on screen and opens the clicked one |
| `app/ui/links/`, `app/src/links*` | The links that agents open. The Rust side claims, checks and opens them; the page reports which sessions are in a pane and shows the toasts |
| `app/ui/widgets/`, `app/src/widgets_panel*` | The widgets panel. The Rust side passes a widget's request to the panel's own gateway and session, and only for the routes it lists. Only `core.js` talks to it |
| `app/ui/browser/`, `app/src/browser*` | The Browser pane, and **Open port**. The Rust side holds the connection to the gateway and passes the screen's bytes on. Only `surface.js` knows noVNC, which comes from npm, and only `core.js` and `channel.js` talk to the Rust core |
| `app/src/control*`, `crates/cli/` | The [control socket](docs/control.md) for scripts, and the `devbox-desktop` command that uses it. The crate holds the protocol that both share |
| `app/src/menu_bar*` | The menu bar item, the closed window and the single instance. The page has no part in it |
| `crates/devbox-client/` | The [gateway client](crates/devbox-client/src/lib.rs), with no GUI code |
| `scripts/build-ui.mjs` | Fills `app/dist` with the page and the parts of `app/web` it draws with |
| `packaging/`, `scripts/release.sh` | The Arch package, and the steps of a [release](../docs/operations/README.md#releasing-the-desktop-app) |

## The Overview

The app opens on the Overview: every project (a top-level session with children) and every other top-level session, over all gateways. Shells are left out. A card shows its gateway, work item, attention reason and steps; a project also shows its roll-up counts. A card moves only when its level changes. A gateway that is out of reach keeps its cards, greyed, with the time it was last seen.

A click or Enter opens the session. The Overview row at the top of the sidebar returns to the page without closing the open terminals. The page reads the session snapshots the core already sends and calls no gateway.

## The sidebar

**Needs you** lists the sessions at level `needs` on every gateway, the longest waiting first. Under it is the tree of each gateway. A gateway that is out of reach keeps its rows, greyed, and none of them are in Needs you.

The ⋯ on a row in the tree marks the session as seen, snoozes or dismisses its attention, restarts it (a forced reconnect), starts a child session, or ends it after asking. A greyed row has no ⋯. A connected gateway's ⋯ starts a new session, shell or agent, on that gateway; the dialog is the dashboard's, with every request going to the Rust core.

| Keys on macOS | Keys on Linux | Does |
|---|---|---|
| Cmd+N | Ctrl+Shift+N | Starts a session on the open session's gateway, else the first connected one |
| Cmd+J | Ctrl+Shift+J | Opens the next session that needs you |
| Cmd+Shift+J | Ctrl+Shift+Alt+J | Opens the newest session that needs you |
| Cmd+Shift+E | Ctrl+Shift+E | Goes to the sidebar, also from a terminal |
| Cmd+Shift+B | Ctrl+Shift+B | Shows or hides the sidebar |
| Cmd+Option+B | Ctrl+Alt+B | Folds or unfolds the widgets panel |
| Cmd+K | Ctrl+Shift+K | Opens the session switcher |
| Cmd+Shift+P | Ctrl+Shift+P | Opens the command palette |
| Cmd+Shift+/ | Ctrl+Shift+/ | Opens the keyboard shortcuts help |
| Up, Down | Up, Down | Moves between rows |
| Left, Right | Left, Right | Folds and unfolds a PM |
| Enter | Enter | Opens the session and goes to its terminal |

The ⋯ also opens a session in a new tab, and for a PM opens a new tab with the PM on the left and its children on the right.

## Commands and sessions

The command palette searches every command and every session with fuzzy matching. The sessions in the list are the sessions across all gateways. Enter runs the selected command or opens the selected session in the focused pane. It includes the session actions from a row's menu: new session, spawn with a prompt, add a child, kill, restart, open in a new tab, open with children, mark as seen or unseen, dismiss and snooze, Nudge, Tell PM and the messages toggle, as well as the pane and tab commands. A session is matched by its title, name and gateway; its random uid is not searched.

The session switcher lists all gateways' sessions with those that need you first, then the most recent activity. Once you type a query, the best match comes first, with waiting and then recent activity breaking ties. Enter opens the selected session in the focused pane; Cmd+Enter on macOS, or Ctrl+Enter elsewhere, opens it in a split to the right.

Both are modal listboxes: type to search, use the arrow keys, Escape to close. The palette and switcher only capture the keys they use; otherwise the terminal keeps its input, including Ctrl+C, Ctrl+R and Escape. **Keyboard shortcuts** in the palette or Settings shows the active bindings, grouped by command, and changes after reloading the keymap file.

## Tabs and panes

A session opens in the focused pane, and it is in at most one pane: opening it again goes there. The buttons in a pane's header split it, zoom it and close it; a narrow pane has no split buttons. Drag the line between two panes to resize them, and double-click it for halves.

Drag a session from the sidebar, or a pane by its header, onto a side of a pane to split it, onto its middle to take its place or swap, or onto a tab to move it there. An empty pane takes it wherever it is dropped. Escape gives the drag up.

| Keys on macOS | Keys on Linux | Does |
|---|---|---|
| Cmd+D, Cmd+Shift+D | Ctrl+Shift+D, Ctrl+Shift+S | Splits to the right, or down |
| Cmd+Shift+W | Ctrl+Shift+W | Closes the pane (Cmd+W closes the window) |
| Cmd+T | Ctrl+Shift+T | Opens a new tab |
| Cmd+Shift+[, Cmd+Shift+] | Ctrl+PageUp, Ctrl+PageDown | Goes to the previous or next tab |
| Cmd+1–9 | Alt+1–9 | Goes to that tab |
| Cmd+Option+arrows | Ctrl+Shift+arrows | Goes to the pane in that direction |
| Cmd+Option+Shift+arrows | Ctrl+Shift+Alt+arrows | Swaps with the pane in that direction |
| Cmd+Ctrl+arrows | Alt+Shift+arrows | Moves the pane's border that way |
| Cmd+Shift+Enter | Ctrl+Shift+Enter | Zooms the pane, or shows all again |
| Cmd+Shift+T | Ctrl+Shift+M | Moves the pane to a new tab |

A terminal never gets these keys. Unbound keys go through to the terminal; no default binding takes Ctrl+R, Ctrl+C or Escape.

The tabs, splits and sessions come back after a quit, from `layout.json` next to `gateways.toml`. A pane connects when it is first shown. A pane whose session has ended or is gone says so and offers to choose another; a new session with the same name doesn't take its place. A layout file that can't be read starts an empty window, is named above the tabs and stays untouched until you change the layout.

## Install

Packages are on the [releases page](https://github.com/cvillarr23/devbox/releases?q=desktop-v&expanded=true), under the tags that start with `desktop-v`. The app has no update check yet: install a newer package over the old one.

| System | Package |
|---|---|
| macOS 15 or later, Apple Silicon | `devbox-desktop_VERSION_aarch64.dmg`: open it and drag the app to Applications |
| Ubuntu 22.04 or later, Mint and others based on them | `sudo apt install ./devbox-desktop_VERSION_amd64.deb` (`arm64` on ARM) |
| Arch | Download the release's `PKGBUILD` into an empty folder and run `makepkg -si` there |
| Other Linux systems | `devbox-desktop_VERSION_x86_64.AppImage` (`aarch64` on ARM): `chmod +x` it and run it. Without FUSE 2, add `--appimage-extract-and-run` |

On Arch, this finds the newest desktop release, then builds and installs its package:

```sh
mkdir -p ~/.cache/devbox-desktop && cd ~/.cache/devbox-desktop && curl -fsSL -o PKGBUILD "$(curl -fsSL 'https://api.github.com/repos/cvillarr23/devbox/releases?per_page=100' | grep -o 'https://[^"]*/desktop-v[^"/]*/PKGBUILD' | head -n1)" && makepkg -si
```

To check a download, put `SHA256SUMS` next to it and run `sha256sum --ignore-missing -c SHA256SUMS`, or on macOS `shasum -a 256 --ignore-missing -c SHA256SUMS`.

**macOS refuses the app the first time,** because it is signed ad hoc and not notarized by Apple. Open it once, close the message, then go to **System Settings → Privacy & Security** and choose **Open Anyway**. Or take the download mark off:

```sh
xattr -dr com.apple.quarantine "/Applications/Devbox Desktop.app"
```

An app you build yourself has no such mark and opens at once.

## Build and run

You need Node 24 and [rustup](https://rustup.rs), which installs the toolchain `rust-toolchain.toml` names.

macOS (Apple Silicon) needs the Xcode command line tools: `xcode-select --install`.

Linux (Debian or Ubuntu) needs:

```sh
sudo apt-get install libwebkit2gtk-4.1-dev librsvg2-dev libxdo-dev libayatana-appindicator3-dev \
  build-essential libssl-dev curl wget file
```

Then, on both:

```sh
cd desktop
npm ci
npx tauri dev                          # build and open the window
npx tauri build --debug --no-bundle    # the binary only: target/debug/devbox-desktop
```

To build an app to install: `npx tauri build --bundles app` on macOS (`target/release/bundle/macos/Devbox Desktop.app`), or `--bundles deb` on Linux.

`app/dist` is made when `tauri dev` or `tauri build` starts. After a change to the page or to `app/web`, start it again. Before plain `cargo` commands run `npm run build-ui` once, because Tauri reads `app/dist` while it compiles.

## Gateways and sign-in

**Add gateway** asks for an address and looks at it first, without sending anything secret. Then it offers what that gateway accepts:

| Gateway | What you enter |
|---|---|
| Access token | The token. The address of a second token port works too |
| Behind a proxy that signs people in | Nothing. The gateway can't tell the app from anyone else behind that proxy |
| Cloudflare Access | The app can't sign in to it yet |

`gateways.toml` in the app's config folder has the id, name, address and kind of sign-in of each gateway (`~/Library/Application Support/dev.devbox.desktop` on macOS, `~/.config/dev.devbox.desktop` on Linux). The token is only in the macOS Keychain or the Linux Secret Service, as the item `dev.devbox.desktop` with the gateway's id as the account. Removing a gateway deletes the item.

- **After an update, macOS asks once per gateway** whether the app may read its item, because the item belongs to the build that saved it. Choose Always Allow. If you refuse, that gateway shows "Sign in again" and the others go on.
- **Linux without a Secret Service** (such as GNOME Keyring or KWallet): the app says so and keeps the token until you quit. It never writes it to a file.
- **`http://` to another machine** sends the token unencrypted. The app warns, and goes on.
- **A changed token** shows as "Sign in again" within about a minute. A new token needs no restart.
- **An old gateway:** the app needs devbox 0.32.45 or later for the session list, and 0.32.89 or later for terminals. It names the version to update to.

## The terminal

- Closing a pane or a tab, or quitting the app, only detaches. The session goes on.
- While the window is closed, every terminal counts as hidden, so another viewer of a session isn't held at its size.
- When the connection drops, the last screen stays, dimmed and without typing, until the new one arrives.
- An idle terminal can become view-only when the session is used elsewhere. It then shows the session at its own size, scaled to fit, until you type, click or scroll in it.
- Terminals stay connected while you look at another one, at most 16 in the whole app: one more closes the one you looked at least recently. When somebody else opens the session of a hidden terminal, the terminal lets go, so that the session gets the other window's size. It connects again when you return or when nobody else uses the session.
- While you type, devbox holds back what it would type into the session itself.
- The settings button in the header opens Settings at Terminal: font, font size and Option as Meta. A change applies to every open terminal at once.
- On macOS the app turns WebKit's limit of 60 frames a second off, so that typing stays fast when macOS draws at half rate. At the start it logs whether WebKit had that switch, and the time between frames.
- Copy and paste are Cmd+C and Cmd+V on macOS, and Ctrl+Shift+C and Ctrl+Shift+V on Linux. A program in the terminal can copy text (OSC 52), but it can't read the clipboard.

## Answering prompts

A session that asks something shows a card between its header and its terminal, in every pane on screen. The cards take at most half of the pane and scroll. A card never takes the keyboard by itself.

- The buttons and confirmations are the dashboard's. A plan can be approved only once you have scrolled to its end, and then after a question. Auto mode asks a second time. "Always allow" names the rule, and trust names the folder. Several questions end in a review step that sends all answers at once.
- An answer in the dashboard, in the terminal or in another window closes the card.
- When the agent has moved on, nothing is typed and the card shows what it asks now.
- While somebody types into the session elsewhere, the buttons wait. Your own typing in this window doesn't block your answer.
- The card says why it can only be read: the gateway takes answers only from people who sign in through Cloudflare Access (`DEVBOX_USER_ACTIONS=access-only`), or it is out of reach.
- A session on a target with an old helper needs `devbox env bootstrap` there first.
- **Answer prompts on cards** in Settings, under General, turns the cards off.

## Messages

The message button in a pane's header shows the session's messages in the place of its terminal. The terminal stays connected behind them, and the same button goes back to it. The number beside the button counts the messages that the agent hasn't read.

- You write as yourself: the message is in the agent's inbox (`devbox msg inbox`) from `user`. A session with children has a thread for each child as well, and there you can write to all children at once.
- The thread is read again every 5 seconds while it is on screen.
- A message that couldn't be sent stays in the box with the reason. Text you haven't sent also stays when you go back to the terminal, until you quit the app.
- **Type into the agent** types one line into the terminal, only while the agent is idle or done.
- A gateway with `DEVBOX_USER_ACTIONS=access-only` lets you read here, and not write.
- **Nudge** and **Tell PM** in a session's menu send the same messages as in the dashboard.

## Notifications and the badge

- A session that starts to need you sends one notification, with its title, the reason in the dashboard's words and the gateway. Never a prompt's text. The app collects for 5 seconds, and several sessions make one notification with their number.
- Clicking it brings the window forward and opens the session.
- No notification for the session in the focused pane, for a muted gateway or in quiet hours. A launch sends none for what already waits. After a lost connection or a sleep, one summary covers the sessions that began to need you meanwhile. It can take about 50 seconds after a wake to notice that the old connection is dead.
- The Dock or launcher badge is the number of sessions that need you on all connected gateways. Quiet hours and muting don't change it.
- A session that needs you has an outline on its sidebar row and on its pane until the gateway says otherwise.
- Notifications run while the app runs. Quitting it stops them; ntfy on the gateway is a separate thing and stays as it is.

| | macOS | Linux |
|---|---|---|
| Notifications | Only from an `.app` bundle (`npx tauri build --debug --bundles app`), which is signed ad hoc. macOS asks once whether to allow them | Through the desktop's notification service (`org.freedesktop.Notifications`). A click needs a service that supports actions |
| Badge | On the Dock icon | Only on launchers with the Unity launcher API, with `libunity` installed |

## The widgets panel

A panel on the right shows the widgets of the session in the pane that has the keyboard, and follows the focus between panes. It is there beside the panes only, not on the Overview or in Settings; a pane with no session says so. **Show the widgets panel** in Settings turns it off (`show` in `[widgets_panel]` of `settings.toml`, `true` by default), and folding it to a strip is remembered (`folded`). A folded panel makes no requests.

The panel shows **Needs me**, **Agent todo**, **Activity**, **Notes**, **Work** and **Git**: the dashboard's own widgets, from copies that the build puts in the app. Which of them show, and in what order, comes from the gateway's settings and the session's layout. The app never runs a script from a gateway, so the panel names the gateway's other widgets and leaves them to the dashboard. Folding one widget lasts until the app is reloaded and is not saved on the gateway. A link clicked in the panel is copied, not opened. A note that isn't saved yet is kept for its session, and if the file changed in the meantime the panel shows the newer text above what you typed.

## Links from agents

When an agent runs `devbox-open` with a link for you, the app opens it in your default browser and shows a toast with the session, the address and **Copy**.

- A link opens in one place. The gateway gives it to the first viewer that claims it, so with the dashboard open on the same session either the dashboard or the app opens it, never both.
- The app claims links for the sessions in a pane of any tab. **Open links from agents** in Settings → General makes that all sessions, or none.
- A link opens at once while the app's window has the focus. Otherwise the app waits 2.5 seconds, so that a dashboard you are using on another computer or phone gets it first.
- Only `http` and `https` addresses without a name or password open. The app checks that itself, whatever the gateway sent.
- Links open for as long as the app runs, also with its window closed.
- When the browser doesn't start, the toast says why and has **Open**. A toast never takes the focus, and one for a link that opened goes away after 12 seconds.
- A script can't open a link through the app: the control socket has no method for it.

## The Browser pane

A gateway can have a browser of its own, a Chrome that runs beside the sessions. Agents open pages in it with `devbox-open --target remote`, and the pane shows its screen. You click and type in it as in any window.

- Open it with **Open the browser** in the command palette or in a gateway's ⋯ menu. It is a pane like the others, at most one for each gateway, and it comes back after a quit.
- **Open port N** in a session's ⋯ menu opens a port that the session listens on, in that browser, and shows the pane.
- When an agent opens a page and no Browser pane is open for that gateway, a toast offers **Show**. With one open, its header names the session. Nothing opens or takes the focus by itself.
- There is one browser for everyone who uses the gateway. **Stop** ends it for all of them, and **Start the browser** starts it again.
- The pane stays connected while another tab is on screen, and closing it disconnects. When the connection is lost, it says so and offers **Reconnect**. It also connects again when the gateway comes back or an agent opens a page.
- The clipboards stay apart: text copied in that browser doesn't reach yours, and yours doesn't reach it.
- The app's own keys, such as those for tabs and panes, stay with the app. Every other key goes to the browser.
- A gateway without a browser has no menu item for it.
- A script can't reach the browser or open a port through the app: the control socket has no method for either.

## Scripts

`devbox-desktop` without a command opens the app. With one it asks the app that is running:

```sh
devbox-desktop gateway list
devbox-desktop session list --gateway home --json
devbox-desktop session open --gateway home --name billing --split right
devbox-desktop notify --title "Build done" --body "All tests passed"
```

[docs/control.md](docs/control.md) has every command, the socket behind them and why a script can't answer a prompt or write to an agent.

The Linux packages put the command on `PATH`; an AppImage takes the same commands after its file name. On macOS, link it once:

```sh
sudo ln -s "/Applications/Devbox Desktop.app/Contents/MacOS/devbox-desktop" /usr/local/bin/devbox-desktop
```

## The menu bar item and the closed window

Closing the window hides it. The connections, the notifications and the count go on. A click on the Dock icon (macOS) or a second launch shows it again; there is only one instance of the app.

The item in the menu bar (the tray, on Linux) shows the number of sessions that need you, the same number as the badge. At 0 it is the icon alone. Its menu has:

- One row for each of those sessions, the longest waiting first: title, reason, age and gateway. A click opens the window on that session. The menu never approves or denies anything. Ages can be up to 30 seconds old.
- **Open Devbox Desktop**.
- **Pause for 1 hour**, which drops notifications for an hour: they aren't sent afterwards. The count stays. While paused the item reads **Resume** with the minutes left. Quitting the app ends the pause.
- **Quit**, which ends the app and closes every connection. It never ends a session.

**Where there is no item**, the app still runs on with its window closed, notifications still come, and launching it again shows the window. GNOME has no such items unless an extension adds them, and the app can't tell that its item is not shown. Quit from **Settings → General → Quit Devbox Desktop**.

Linux shows the item through `libayatana-appindicator3`, which the `.deb` and the `PKGBUILD` depend on. Without the library the app logs that there is no item and runs on.

## Settings

Settings opens in the main window from the sidebar button, Cmd+, on macOS (in the app menu) or Ctrl+, on Linux. The General section holds **Open the app on** (Overview or the last layout), **Answer prompts on cards**, and **Open links from agents** and **Show the widgets panel**, and has **Quit Devbox Desktop**. The Terminal section holds the font family, font size and Option as Meta; the Gateways section is the same list and dialogs as the sidebar; the Notifications section has the quiet hours, a switch per gateway and what the system allows; the Keymap section lists the active bindings and the file's problems and has Reload and Keyboard shortcuts. Escape or Back closes it, and opening a session closes it.

Terminals behind the Settings page stay mounted and connected. They receive no size while Settings is open and get their size back when it closes.

`settings.toml`, next to `gateways.toml`, belongs to the Rust core and is written through a temporary file and a rename. The General section's settings are in `[startup]` as `open_on` (`overview`, the default, or `last-session`), in `[prompts]` as `show_cards` (`true` by default), and in `[links]` as `claim_for` (`panes`, the default, `all` or `none`); the Terminal section's are in `[terminal]`, as `font_family`, `font_size` and `option_as_meta`; the Notifications section's are in `[notifications]`, as `quiet_from`, `quiet_to` (`HH:MM` local time, both or no quiet hours) and `muted` (gateway ids). `[links]` also has `viewer`, the id that the app claims links with, made on the first start. A key the app doesn't know stays in the file across a change. A value that can't be used falls back to its default, and the page names the key above the section. A file with a syntax error starts the app on defaults and is shown on the page, but stays untouched until a change is saved. No secret goes in this file.

With **Open the app on** set to the last layout (`last-session` in the file), a launch shows the saved tabs and panes, and the Overview when there is nothing in them. It waits for no gateway: each pane says how its session is.

The Keymap section and the shortcuts help use `keymap.toml`, next to `gateways.toml`. It is read-only to the app: the app never writes it. Its `[bindings]` table maps a command id to a chord:

```toml
[bindings]
"layout.split-right" = "meta+alt+x"
```

Chords name modifiers (`meta`, `ctrl`, `alt`, `shift`; aliases `cmd`, `command`, `super`, `control`, `opt`, `option`) and a key, separated by `+`. The key can be a letter, a digit, a name such as `arrowleft`, `pageup`, `escape`, `enter` or `bracketleft`, or punctuation such as `[`, `]`, `,`, `.`, `/`. Shifted punctuation is matched by its physical key too, so `meta+shift+bracketleft` works for `{` on a US layout. A user entry replaces that command's default. An unknown command id or an unreadable chord is named in Settings and the default stays. A chord that collides with another command's default is refused (and both commands keep their defaults) unless the other command is rebound in the same file; a chord the terminal normally needs, such as `ctrl+c`, is accepted with a warning. Missing file means all defaults; a malformed file is named and left untouched. Choose **Reload** after editing to re-read it without restarting.

## Checks

```sh
npm run build-ui
cargo fmt --check
cargo clippy --all-targets --locked -- -D warnings
cargo test --locked
node --test 'scripts/*.test.mjs'
```

`cargo test` also runs the live tests of `devbox-client`. They start a gateway of their own in a new folder under `/tmp` and remove it at the end, so they never touch a running gateway. They need `ttyd`, `zellij` and a `python3` with the packages of `requirements.txt` on `PATH`, and fail with the name of what is missing. Without those tools, run `cargo test --locked -p devbox-client --lib`. In CI they have a workflow of their own, `desktop-client.yaml`, which also runs when the gateway changes.

The built app must not reach a remote address. A debug build checks that itself and exits 0 only when a remote `fetch` and a remote script are both refused (on Linux without a display, put `xvfb-run -a` before the binary):

```sh
npx tauri build --debug --no-bundle
DEVBOX_DESKTOP_CSP_CHECK=1 target/debug/devbox-desktop
```

Tauri applies the content security policy to the files of a built app, so don't use `tauri dev` to check it.

On a Retina display `devicePixelRatio` is 2: in `npx tauri dev`, open the web inspector from the context menu and type it in the console.

## Rules for UI work

- **The page never calls a gateway.** The Rust core owns every connection and secret. Some modules in `app/web/ui` call `fetch('/api/…')` themselves (`session/new-session.js`, `session/session-actions.js`, `session/membership.js`, `terminal/terminal-viewer.js` and others). Don't use those parts in the app as they are. Give the component its data and callbacks as props, by changing it in `app/web/ui` for both the dashboard and the app. Don't replace `window.fetch`, and don't copy a component.
- **No `<style>` element in `index.html`.** Tauri would add a nonce to `style-src`, browsers would then ignore `'unsafe-inline'`, and the terminal needs it.

## Versions that were run

| System | Version | What ran |
|---|---|---|
| macOS, Apple Silicon | 15.8.3 | Built, opened, the remote-address check, a picture in light mode (CI) |
| Ubuntu 22.04 | WebKitGTK 2.50.4 | Built, opened under a virtual display, the remote-address check, pictures in light and dark (CI, with GPU compositing off) |

Every release also installs and opens its packages, in CI and without a GPU: the `.deb` on Ubuntu 22.04, 24.04 and 26.04, the AppImage on Ubuntu 24.04 and Arch, the `PKGBUILD` on Arch (WebKitGTK 2.50 to 2.54), and the `.dmg` on macOS 15 and 26. That is why macOS 15 and WebKitGTK 2.50 are the oldest versions the packages accept.

Not run yet: `tauri dev` on a desktop, a Retina display, the packages on a desktop with a GPU, and Mint.
