# tests

- `unit/<package>/`: Python unit tests, one folder per `app/devbox/` package. A fixture shared across packages goes in `unit/conftest.py`.
- `repo/`: tests of files outside `app/` (installers, release and backup scripts, compose, `bin/`, `config/`, `check_skills`) and of the launchers at `app/`.
- `smoke/`: scripts run against a live install by CI or by hand, not collected by pytest (`test_msg_check.py` beside `msg_check.py` is the exception). See [validation](../docs/operations/validation.md).
- `web/`: the JS tests for `app/web/`, run with `node --test 'tests/web/**/*.test.{cjs,mjs}'`. `web/ui/` holds the component tests and their snapshots (`UPDATE_SNAPSHOTS=1 node --test tests/web/ui/` rewrites them).
- `fixtures/`: recorded agent hook payloads and screens, usage transcripts, GitHub responses.

`conftest.py` here puts `app/` on `sys.path`, and clears the variables `provider_env` sets so a test run inside a provider session behaves the same as outside it. The repo-root `conftest.py` clears `DEVBOX_*` variables so a test run inside a devbox session can't reach the live gateway. Where a new test goes is described in [Layout: tests](../docs/design/layout.md#tests-one-tests-root).
