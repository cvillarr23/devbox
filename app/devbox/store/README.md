# devbox.store

Persistent state and configuration:

- `devbox_store`: sessions, their metadata and state files under the state directory.
- `environments`: SSH environments (targets) and the transport commands to reach them.
- `user_config`: the user's `config.toml`.
- `providers`: the model provider registry (`[providers.<id>]`) and key reference parsing; never a key.
- `settings_registry`: every setting the Settings page and `config.toml` know, with validation.
- `work_items`: GitHub and Jira work items attached to sessions.
- `events`: the append-only event log.
- `message_edges`: how many messages each session sent another (`message_edges.json`, uids, counts and times only), written by the router on each send, behind `GET /api/messages/edges`.
- `history`: the index of ended sessions (`history.jsonl`), written on kill and rebuilt from the archive, behind `GET /api/history`.
- `stats`: the local usage, cost and reliability rollup (`stats/daily.jsonl`) and the per-session `stats.json` sidecars the status hub keeps, behind `GET /api/stats` and `devbox stats`.
- `stats_collector`: the telemetry collector's installs (`stats/installs.json`, token hashes only), the rows they push (`stats/installs/<name>/daily.jsonl`) and its controls, behind `POST /api/stats/push`, `GET /api/stats?install=` and `devbox stats installs|add-install|revoke|forget`.
- `telemetry_catalog`: every telemetry event and field a gateway may push, with its type, and `validate`/`validate_row`. Standard library only; it writes `telemetry-ingest/catalog.json` and the tables in `docs/guide/telemetry.md`.
- `stylesheet`: joins the files a stylesheet `@import`s, for the gateway to serve `ui/theme/base.css` as one response.
- `migrate_sessions`: moving sessions between environments.

**May import:** only the shared modules directly in `devbox/`, and no package (see [the package README](../README.md)). What a session's agent is doing is read and written by `agents.agent_state`, on top of this package.

**Remote helper bundle:** `devbox_store`, `events`, `work_items`, `user_config`, `settings_registry` and `providers` ship to SSH targets (`bootstrap.BUNDLE_APP_FILES`). Keep them free of imports that aren't bundled.

**Tests:** `tests/unit/store/`: `test_devbox_store.py`, `test_events.py`, `test_history.py`, `test_jira_work_items.py`, `test_migrate_sessions.py`, `test_providers.py`, `test_settings_environments.py`, `test_settings_registry.py`, `test_stats.py`, `test_stats_collector.py`, `test_stylesheet.py`, `test_telemetry_catalog.py`, `test_user_config.py`, `test_work_items.py`.

**Docs:** [Configuration: persistent directories](../../../docs/reference/configuration.md#persistent-directories), [Jira work items](../../../docs/guide/work-items.md#jira-work-items), [History index](../../../docs/design/pm-workspace.md#history-index-written-on-kill), [`devbox stats`](../../../docs/guide/usage.md#devbox-stats-usage-cost-and-reliability-over-days), [Telemetry](../../../docs/guide/telemetry.md), [Settings page](../../../docs/reference/configuration.md#settings-page), [Model providers](../../../docs/reference/providers.md), [Operations: moving sessions between environments](../../../docs/operations/README.md#moving-sessions-between-environments).
