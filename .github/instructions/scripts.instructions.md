---
applyTo: "scripts/**,.github/workflows/**"
---

# Scripts and workflows review instructions

The release pipeline is `scripts/release-ci.sh`, `scripts/release.sh`, `.github/workflows/release.yaml` and `image.yaml`. The installers are `scripts/install-macos.sh` and `app/native_install.py` (a launcher for `app/devbox/install/native_install.py`). `docs/operations/README.md` ("Releasing") documents the flow.

## Bash pitfalls

- **`set -e` does not apply inside `$(...)`.** A failed API call in a command substitution falls through to the default. Propagate the error explicitly. (#361)
- **`|| true` around a polling query** turns an expired token into an endless loop. Bound the retries, or abort when the query fails without usable output. (#361)
- **SIGPIPE with `pipefail`.** A consumer that exits early, such as `awk` on its first match or `head`, can fail the pipeline with status 141. Read the whole stream. (#363)
- **Anchor commit-subject matches.** `Release v` also matches "Release volumes...". Match `^Release vX.Y.Z$`. (#361)
- **Keep the exit status separately.** A failed command can leave the captured error text empty. (#357)
- **JSON-encode values written into JSON status files.** Diagnostics can be multiline. (#357)

## Release invariants

- **Manual runs** (`workflow_dispatch`) must not push a non-main ref to `main` or skip the green-`ci.yaml` gate for a fresh release. `release.yaml` does not enforce this yet. #458 tracks the fix, and changes must not widen the gap. (#363)
- **Recovery is idempotent.** Rerunning a failed job reuses a release commit or tag that was already pushed. It must not create a sibling commit or tag. It refuses an existing tag that points elsewhere. (#361, #363)
- **Never move Latest backwards** when an older release is recovered after a newer one was published. (#361)
- **Pins must be strictly newer** than the last tag before a resume. (#363)
- **A follow-up release is scheduled** after a recovery, so the merge that triggered it is not left unreleased. (#363)
- **Bot pushes do not trigger CI.** Readiness checks must account for automated release commits. (#361)

## Installers

- **Destructive paths need a dedicated directory.** Do not let uninstall or `--purge` remove a shared prefix such as `~/.local`. (#389)
- **Resolve relative paths** before writing them into a LaunchAgent or symlinks. (#389)
- **Keep custom settings across updates.** Recover a custom prefix from the installed plist. (#389)
- **Recovery advice in error messages** must work through the supported installer. (#373)
