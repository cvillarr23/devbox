# Third-party components

Devbox's MIT license applies to its own code. Included tools retain their respective licenses and distribution terms.

- **Driftty**: https://github.com/mdp/driftty, revision recorded in `app/web/vendor/driftty/REVISION`. Its MIT license is preserved beside the bundled client, including the upstream copyright notices.
- **Preact, htm and preact-render-to-string**: https://github.com/preactjs/preact (MIT), https://github.com/developit/htm (Apache-2.0) and https://github.com/preactjs/preact-render-to-string (MIT), versions recorded in `app/web/vendor/preact/REVISION`. Their licenses are preserved in `app/web/vendor/preact/LICENSE`.
- **dagre and graphlib**: https://github.com/dagrejs/dagre and https://github.com/dagrejs/graphlib (MIT), the graph view's layout, versions recorded in `app/web/vendor/dagre/REVISION`. Their licenses are preserved in `app/web/vendor/dagre/LICENSE`.
- **IBM Plex Sans, JetBrains Mono and Figtree**: fonts from the Fontsource packages recorded in `app/web/vendor/fonts/REVISION`, under the SIL Open Font License 1.1, preserved in `app/web/vendor/fonts/OFL.txt`.
- **Lucide icons**: https://github.com/lucide-icons/lucide, ISC. The icon paths in `app/web/ui/icons.js` are drawn from Lucide; its license is preserved in `app/web/vendor/lucide/LICENSE`.
- **ttyd**: https://github.com/tsl0922/ttyd, commit `2922cb89f518bae4d0fcf4d757a7419638fc71fc`. GPL-3.0; the image includes corresponding source and build inputs at `/usr/local/share/devbox/ttyd-source.tar.gz`. This repository's Dockerfile documents the compilation procedure.
- **Zellij**: https://github.com/zellij-org/zellij, version 0.46.2, MIT.
- **Oh My Zsh**: https://github.com/ohmyzsh/ohmyzsh, commit `60c9a7a839b790cd905d0fd4419435124fd1bdc0`, MIT; source and license are retained under `/opt/oh-my-zsh`.
- **uv**: https://github.com/astral-sh/uv, version 0.12.23, MIT or Apache-2.0; licenses are preserved in `config/UV-LICENSE-*` and `/opt/devbox/config` in the image.
- **noVNC**: https://github.com/novnc/noVNC, Debian package; component licenses are preserved under `/usr/share/novnc` and `/usr/share/doc/novnc` in the image. The desktop app has its own copy of the core library from the npm package `@novnc/novnc`, version in `desktop/package-lock.json`, unmodified. MPL-2.0, with parts under BSD and MIT licenses; its license files are in the app beside it, under `static/vendor/novnc`.
- **websockify, x11vnc, Xvfb, Openbox**, and other Debian packages: original package copyright and license files are retained under `/usr/share/doc` in the image.
- **Codex CLI** and **Claude Code**: pinned npm packages, with their upstream license notices retained in their installed packages.
- **Google Chrome**: distributed under its original Google Chrome terms and bundled third-party notices. Devbox's MIT license does not apply to Chrome.
- **Node, Python, kubectl**, and Python dependencies: their original upstream licenses apply.

- **Docker seccomp policy**: https://github.com/moby/profiles, commit `2ceae35d351c156cb5a8efc0fdc4a08cf94569d8`. Apache-2.0; license preserved in `config/MOBY-LICENSE`. Devbox adds private namespace/mount support and resolves an OCI variant for Kubernetes.
