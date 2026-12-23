# GitHub login

The gateway's `gh` drives the PR watcher, `devbox wait-ci` and the PR links on session cards. **Settings → GitHub** logs it in without a shell in the gateway's container.

## Log in

1. Open **Settings → GitHub**. It shows who `gh` on the gateway is logged in as, the token's scopes and where the token is stored, or "Not logged in".
2. Press **Log in to GitHub**. The gateway starts `gh auth login --web` and the section shows a one-time code. A new tab opens <https://github.com/login/device>, and the code is copied to the clipboard when the browser allows it.
3. Enter the code on github.com and approve the **GitHub CLI** app. The section follows the login and shows the account once `gh` has it. The code is valid for 15 minutes.

The device flow needs no callback URL, so it works behind Cloudflare Access or any other proxy in front of the dashboard. The PR watcher and `wait-ci` use the new login on their next poll, with no restart.

`gh` asks for its default scopes (`repo`, `read:org` and `gist`) plus `workflow`, and sets `https` as the git protocol for github.com.

## Where the token lives

`gh` stores the token itself, as `gh auth login` in a terminal would. In the container image that is `~/.config/gh/hosts.yml` (or `$GH_CONFIG_DIR`), under the persistent home: the `devbox-home` volume in Compose and `/data/home` on the PVC in Kubernetes. The login therefore survives a gateway restart. On a native Mac install, `gh` uses the macOS keychain.

The token never reaches the browser. The dashboard only receives the one-time code, the verification URL and the status. The code is useless without your own GitHub session. The gateway log has one `github-login outcome=…` line per login, with no code and no token.

## Log out

**Log out** runs `gh auth logout` on the gateway for every github.com account. GitHub keeps the token valid until you revoke it under **Settings → Applications → GitHub CLI** on github.com.

## GH_TOKEN takes precedence

When `GH_TOKEN` or `GITHUB_TOKEN` is set in the gateway's environment, `gh` uses it and ignores any stored login. The section then shows the variable as the token's source and turns off **Log in** and **Log out**, because neither would change anything. Remove the variable from the deployment to use the Settings login.

## Sessions on other targets

This login is for the gateway's own `gh`. Sessions on the gateway use the same home, so they share it. Sessions on a remote target (an SSH host or a workers pod) still log in there with `gh auth login` in a session terminal for now.
