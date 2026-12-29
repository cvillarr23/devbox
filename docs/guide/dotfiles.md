# Dotfiles

Settings → System → **Dotfiles** shows whether your dotfiles checkout is up to date with its remote, and brings it up to date with one button. It works with any Git repository that has an installer script.

It covers the machine or container the gateway runs on. Remote environments are not checked or synced.

## First setup

1. Clone your dotfiles where the gateway runs. It must be a Git clone whose branch has an upstream; a copy without `.git` can't be checked. In a container, put it on a volume, so it survives a new image.

   ```sh
   git clone https://github.com/you/dotfiles.git ~/dev/dotfiles
   ```

2. Run the installer once, from a terminal outside a devbox session:

   ```sh
   devbox-setup-home --dotfiles ~/dev/dotfiles
   ```

   When the installer succeeds, this saves the checkout, the installer and its arguments in the settings. A different checkout that is already set stays. Inside a devbox session it saves nothing, because an agent could be running it. You can also skip this step and fill in the three fields on the Settings page:

   | Field | Meaning |
   | --- | --- |
   | Checkout path | An absolute path or one starting with `~/`. Empty turns the feature off. |
   | Installer | A script inside the checkout, `install.sh` by default. Empty means a sync only pulls. |
   | Installer arguments | Passed on every run, quoted as in a shell. |

3. Press **Check now**.

devbox uses the Git login the machine already has and never asks for one. If the fetch needs a login, set it up in a terminal first (`git fetch` in the checkout must work without a question). A login inside a remote URL is removed from every message.

## What the status means

| Status | Meaning |
| --- | --- |
| Up to date | Nothing to pull, and nothing uncommitted. |
| Behind | The remote has commits this machine doesn't. |
| Ahead | This machine has commits that aren't pushed. |
| Diverged | Both. Sync can't help; merge or rebase in a terminal. |
| Uncommitted changes | Files that are edited or not in Git, listed by name. The text also says how far behind the checkout is. |
| No upstream | No branch is checked out, or it follows no remote branch. |
| Not checked yet | devbox has not fetched since the path was set. |
| Can't check | The reason, for example a failed login or a path that isn't a checkout. |

devbox fetches once an hour while a path is set. A fetch changes none of your files. Nothing is pulled until you press Sync.

`devbox dotfiles status` prints the same in a terminal; `--refresh` fetches first. Agents can read the status, also in the two-pod layout and on a remote target, where the gateway answers through the session's helper, so run it inside a session there. Only you can sync, run the installer or change the settings, from the dashboard.

## Sync

**Sync** fetches, fast-forwards the checkout, and runs the installer if the pull brought in commits or the installer hasn't finished since the last pull. **Run installer** runs it without pulling.

- Your edits are safe. devbox never stashes, resets, commits or pushes. If an incoming commit touches a file you edited, or one that exists here but isn't in Git, the sync stops, changes nothing and names the files. Edits to other files stay as they are.
- The installer runs from the checkout as the user the gateway runs as, with no terminal, so it must not ask questions. It is stopped after 10 minutes, along with what it started. A custom `~/.zshrc` and `~/.zshenv` are backed up first.
- The card shows what was pulled, and the end of the installer's output. If the pull worked and the installer failed, it says both, and the next sync runs the installer again.
- If the gateway stops during a sync, the card says which step was cut off.
- Submodules aren't updated. If your repository uses them, have the installer run `git submodule update --init`.
