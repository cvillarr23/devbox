# Devbox Desktop

The desktop client for devbox gateways: Tauri 2, the system's web view, and the dashboard's components from `app/web/ui`. No TypeScript and no bundler. So far it opens an empty window; [the design record](../docs/design/desktop-app.md) says what it is for.

| Path | Holds |
|---|---|
| `app/` | The app: the Rust core, the Tauri configuration and the page in `ui/` |
| `crates/devbox-client/` | The [gateway client](crates/devbox-client/src/lib.rs), with no GUI code |
| `scripts/build-ui.mjs` | Fills `app/dist` with the page and the parts of `app/web` it draws with |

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

`app/dist` is made when `tauri dev` or `tauri build` starts. After a change to the page or to `app/web`, start it again. Before plain `cargo` commands run `npm run build-ui` once, because Tauri reads `app/dist` while it compiles.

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

Not run yet: `tauri dev` on a desktop, a Retina display, and the oldest versions the app aims for (macOS 13, WebKitGTK 4.1's first releases).
