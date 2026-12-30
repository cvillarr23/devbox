# Model providers

A provider is a named model service a session can use instead of your Claude plan or Codex login, such as OpenRouter, OpenCode or Ollama on your own machine. devbox keeps a list of them under `[providers.<id>]` in `config.toml` and `local.toml`. Each entry holds a **reference** to its key, never the key itself.

This page covers the registry and key references: what you can store, where keys live, how a session runs on a provider, and the API that model lists, spawning and the session picker use. Settings > **Providers** is where you add, edit and remove providers.

## What devbox never does with a key

- It never writes a key to `config.toml`, `local.toml`, the environments files, session metadata or the state directory. Those files hold only a reference.
- It never logs a key, puts one in an error message, or returns one from an API, a helper operation or the Settings page. The audit line for a save names the provider id and its reference.
- It never echoes a value that failed to parse as a reference, because that value may be a key someone pasted into the wrong field.
- A key pasted on the Settings page goes once to your own OpenBao or Vault path, to [devbox's own path](#devboxs-own-path) when it has one, or to the Keychain on a native macOS install. From then on only its reference is used.

## Fields

```toml
[providers.openrouter]
label = "OpenRouter"                          # shown in pickers; default: the id
anthropic_url = "https://openrouter.ai/api"   # Anthropic Messages API base URL, for Claude Code
responses_url = ""                            # OpenAI Responses API base URL, for Codex
key = "env:OPENROUTER_API_KEY"                # a reference: bao:<path>#<field>, env:<VAR>, keychain:<service> or none
models = "openrouter"                         # where the model list comes from
model = "z-ai/glm-5"                          # the model sessions start with
small_model = ""                              # quick background work; default: model
context = 200000                              # context window in tokens; default: the agent's own
autocompact = "500k"                          # auto-compact size; empty follows the session setting
limit_usd = 15                                # spending limit in USD; default: none
limit_period = "monthly"                      # daily, weekly or monthly
auto_max_cost = 0.5                           # automatic model: highest cost per ticket in USD
auto_min_score = 45                           # lowest benchmark score
auto_min_gain = 3                             # points a dearer model must score above a cheaper one
auto_never = []                               # model ids never to pick
auto_claude = false                           # whether Claude models can be picked
```

| Field | Rules |
| --- | --- |
| id (the table name) | Lowercase letters, digits, `-` and `_`, starting with a letter or digit, up to 64 characters. Environments and sessions refer to a provider by its id. |
| `anthropic_url`, `responses_url` | `http` or `https` URLs, checked like the URL settings. At least one is required. A provider without `anthropic_url` can't run Claude Code, and one without `responses_url` can't run Codex. |
| `key` | A reference (below). Empty means no key yet. Such a provider is listed with a **No key** badge. |
| `models` | One of `openrouter`, `opencode`, `ollama` or `generic` (`GET /v1/models`). Leave it empty to type model names. |
| `label`, `model`, `small_model` | One line, up to 200 characters. `model = "auto"` makes the [automatic model](#automatic-model) the default. `small_model` is always a model id. |
| `context` | A positive whole number. |
| `autocompact` | `off`, or a token count from 100k to 1M (`500k`, `500000`). Overrides the session auto-compact setting for sessions on this provider; empty follows it. See [Compaction](#compaction). |
| `limit_usd`, `limit_period` | A [spending limit](#spending-limit): an amount above 0, and `daily`, `weekly` or `monthly`. Both or neither, and only with `models = "openrouter"`. |
| `auto_max_cost`, `auto_min_score`, `auto_min_gain`, `auto_never`, `auto_claude` | What the [automatic model](#automatic-model) is picked from: an amount above 0, two numbers of points from 0, a list of model ids, and `true` or `false`. The values above are the defaults. Only with `models = "openrouter"`. |

Blank values and unknown keys are dropped. A `local.toml` entry replaces the `config.toml` entry with the same id as a whole, the same way a dashboard environment replaces a file entry. Removing the `local.toml` entry brings the `config.toml` entry back. An entry that doesn't validate is listed on the Settings page with its error, and `load()` and `get()` skip it.

## Presets

**Add provider** starts from one of these. Every field can be changed before saving.

| Preset | `anthropic_url` | `responses_url` | Key | Model list |
| --- | --- | --- | --- | --- |
| OpenCode Go (`opencode-go`) | `https://opencode.ai/inference/go/anthropic` | | `env:OPENCODE_API_KEY` suggested | `opencode` |
| OpenCode (`opencode`) | `https://opencode.ai/inference/anthropic` | `https://opencode.ai/inference/openai/v1` | `env:OPENCODE_API_KEY` suggested | `opencode` |
| OpenRouter (`openrouter`) | `https://openrouter.ai/api` | | `env:OPENROUTER_API_KEY` suggested | `openrouter` |
| Ollama (`ollama`) | `http://localhost:11434` | | `none` | `ollama` |
| Other compatible URL (`generic`) | you enter it | you enter it | | `generic` |

The OpenRouter preset suggests `autocompact = "500k"`. Existing providers without the field keep following the session setting until you set it.

## Key references

| Reference | Meaning |
| --- | --- |
| `bao:<path>#<field>` | The `<field>` of the KV v2 secret at `<path>` in the configured OpenBao or Vault server (`[secrets]`), read with [your login or devbox's service account](#which-login-reads-a-bao-key). The path starts with the mount, for example `bao:secret/team/llm#api_key`. A part may be `{entity}`, which is replaced by your token's identity entity id. |
| `env:<VAR>` | The variable `<VAR>` in the gateway's environment. The Settings page also accepts a bare `VAR`. |
| `keychain:<service>` | The password of the macOS Keychain's generic-password item for `<service>`. Native macOS only (see [The macOS Keychain](#the-macos-keychain)). |
| `none` | The provider takes no key, like Ollama on your own machine. Agents are sent a placeholder because Claude Code requires a non-empty token. |

`bao:` paths go into API URLs, so they can't contain `..` or empty parts, and each part uses only letters, digits, `.`, `-` and `_`. The mount is looked up the same way the `bao` and `vault` CLIs do it (`sys/internal/ui/mounts`), and it must be a KV version 2 mount.

### Pasted keys and the personal path

With `[secrets]` configured, the editor offers **Paste key**. The gateway saves the key to:

```
secret/users/<entity id>/devbox/providers/<provider id>   field api_key
```

and stores the reference `bao:secret/users/{entity}/devbox/providers/<provider id>#api_key`. Because `{entity}` is filled in when the reference is used, a `config.toml` shared by a team still resolves to each user's own key. Removing a provider leaves the secret in place. Delete it with `bao kv delete` if you no longer want it.

The path needs a templated policy that gives each user their own subtree. Attach it to the OIDC role the dashboard login uses:

```hcl
path "secret/data/users/{{identity.entity.id}}/*" {
  capabilities = ["create", "read", "update"]
}
path "secret/metadata/users/{{identity.entity.id}}/*" {
  capabilities = ["read", "list", "delete"]
}
```

The policy keys on `identity.entity.id`, not `identity.entity.name`. An entity's name is set by whoever creates the entity, can be changed by an operator, and can contain characters that don't fit in a path. The id is fixed and is what `auth/token/lookup-self` returns, so devbox fills `{entity}` from the same value the policy matches on. A token without an entity (a root or orphan token) can't use the personal path. Log in from the dashboard instead.

### The macOS Keychain

On a native macOS install the gateway runs as you, so a key can stay in your Keychain, with no OpenBao or Vault and no environment variable. `keychain:<service>` is read with `security find-generic-password -s <service> -w`. `<service>` uses letters, digits, `.`, `-` and `_`. On Linux and in Docker such a reference gives a **Key error** and a session on it is refused.

On the Settings page, **Save to Keychain** stores a pasted key as the item `devbox-<provider id>` (account `devbox`), replacing an earlier one, and saves the reference `keychain:devbox-<provider id>`. The key is passed to `security` on standard input, never in its arguments. It can be up to 1024 printable ASCII characters. To add an item yourself:

```sh
security add-generic-password -U -s devbox-openrouter -a devbox -w   # asks for the key
```

Removing a provider leaves the item in place. Delete it with `security delete-generic-password -s devbox-<provider id>`.

The Keychain must be unlocked for the account devbox runs as. The LaunchAgent of a logged-in user has that. A gateway or session started over SSH may not, until you run `security unlock-keychain`.

The gateway reads a `keychain:` reference itself, including for a session on a remote environment, and sends that environment's helper the key. A helper older than the `keychain-ref` feature is refused.

### Which login reads a `bao:` key

| Path | Read with |
| --- | --- |
| Contains `{entity}` (the personal path) | Your dashboard login, always. When it expires, new sessions, `--model auto` and the spending check on that provider fail until you log in again. |
| Below [devbox's own path](#devboxs-own-path) (`secrets.provider_path`) | devbox's own service account, always. Without a role or a token file it is an error. |
| Any other path, on a machine with a Kubernetes role and a service-account token file | devbox's own service account. No user login is needed. |
| Any other path, on any other machine | Your dashboard login |

The service account is the one of the pod that reads the key. It needs `secrets.k8s_role` (`DEVBOX_BAO_K8S_ROLE`) and the projected token at `DEVBOX_BAO_JWT_FILE`, the same two that [`devbox bao-elevate`](../guide/secrets.md#elevated-openbao-access-devbox-bao-elevate) uses. In the two-pod Kubernetes layout the gateway sends its role with the request; when it has none, the workers pod uses its own. The token file is always the pod's own.

devbox logs in with `POST /v1/auth/kubernetes/login`, keeps the token in memory only, and replaces it with a new login shortly before it expires. It never reads or writes `~/.vault-token` for this.

There is no fallback. If the service account can't log in or its policy refuses the path, that is the error you see, and your own login isn't tried. So on a machine with a role, a shared path such as `bao:secret/team/llm#api_key` must be in the role's policy:

```hcl
path "secret/data/team/llm" {
  capabilities = ["read"]
}
```

**The trade-off.** Every session in that pod can use the pod's service account, so an agent there can read any key the role can read, at any time and without you being logged in. A key on the personal path can only be read while your login lasts. Put a spending limit on the key itself at the provider, and give the role only the paths devbox needs.

A helper older than the `provider-service-login` feature still reads every path with your login. Run `devbox env bootstrap <environment>` to update it.

### devbox's own path

Set `secrets.provider_path` (`DEVBOX_SECRETS_PROVIDER_PATH`) to a KV v2 path that only devbox's service account can use, for example `secret/devbox/providers`. The change applies at once. Then:

- A key pasted on the Settings page is saved to `<path>/<provider id>`, field `api_key`, with the service account. Without the setting it goes to your personal path, as before.
- Those keys are read with the service account only, so a provider works without your login. The [trade-off](#which-login-reads-a-bao-key) above applies to every key there.

The role needs this policy (KV v2 mounted at `secret`):

```hcl
path "secret/data/devbox/providers/*" {
  capabilities = ["create", "read", "update"]
}
```

**Move a key you already saved.** **Move key** on the provider's row in Settings > Providers (`POST /api/providers/{id}/move-key`) copies a key from your personal path to devbox's own path. You must be logged in for the move, because the old copy is read with your login. devbox writes the copy, reads it back, and only then changes the provider's reference. The key itself is never in the answer.

- The old copy stays unless you turn on **Also delete the old copy** (`remove_old`). It also stays if another provider uses it, or if the secret holds anything besides the moved key. Deleting removes all versions, and needs `delete` on the path's metadata, which the personal-path policy above gives.
- A different key already at the new place is never replaced: the move is refused.
- If a move is cut off, run it again.
- Sessions that already run on the provider can still resume and be succeeded after the move.

A helper older than the `provider-own-path` feature is refused for these keys. Run `devbox env bootstrap <environment>` to update it.

### Where `bao:` references are read

- With the gateway's own OpenBao login (a native install, or a container whose sessions run locally), the gateway reads the key itself.
- When the dashboard login lives on a remote environment (the two-pod Kubernetes layout), the gateway sends the check or the write to that environment's helper as the `provider-key` operation, together with the address, namespace, label and Kubernetes role. The key is read there and never sent back. A helper older than the `provider-key` feature gets a **Key error** badge and a save error telling you to run `devbox env bootstrap <environment>`.
- `env:` references always read the gateway's environment.
- A session's key is read the same way when it starts or resumes (see [Remote environments](#remote-environments)).

### Failure messages

Each message names the reference and what to do, and never the key:

| Situation | Badge | Message (after `<reference>: `) |
| --- | --- | --- |
| `env:` variable unset | No key | `VAR is not set in the gateway's environment; set it and restart devbox` |
| No Keychain item | No key | `there is no Keychain item for the service <service>` |
| Keychain locked | Key error | `the Keychain is locked: unlock it (`security unlock-keychain`) from the account devbox runs as` |
| Keychain reference off macOS | Key error | `the Keychain is only available on a native macOS install, not on Linux or in Docker` |
| No key yet | No key | `this provider has no key yet; add one in Settings, Providers` |
| Nothing at the path | No key | `nothing is stored at <mount><path> yet` |
| Field missing | No key | `<mount><path> has no <field> field` |
| Not logged in | Key error | `not logged in to OpenBao: log in from the dashboard` |
| Login expired | Key error | `the OpenBao login has expired: log in again from the dashboard` |
| Policy refuses your login | Key error | `permission denied for <mount><path> with your login: check your OpenBao policy` |
| Policy refuses the service account | Key error | `the service account (role <role>) is denied <mount><path>: check the role's OpenBao policy` |
| devbox's own path, no role | Key error | `devbox's own path is read with its service account, and no Kubernetes role is set (secrets.k8s_role)` |
| Service account login refused | Key error | `the service account (role <role>) could not log in: OpenBao login failed (<status>): <reason>` |
| Not KV v2 | Key error | `<path> is not in a KV v2 mount` |
| Server down | Key error | `OpenBao is unreachable (URLError)` |
| `[secrets]` unset | Key error | `OpenBao is not configured: set the [secrets] address in Settings` |

With `provider = "vault"` the messages say Vault. The listing checks every key at once and gives up after 15 seconds, so an outage shows error badges and doesn't hang the page.

## Default provider per environment

An environment can name a provider that its new sessions use unless a spawn picks another one:

```yaml
environments:
  workers:
    type: kubernetes
    # ...
    default_provider: opencode-go
```

The Settings editor for environments has a **Default provider** field. The built-in `local` environment can be edited for this field only, which writes `local: {type: local, default_provider: ...}` to `environments.local.yaml`. Clearing it makes `local` built in again. Saving an environment refuses a provider id that isn't in the registry, and removing a provider is refused while an environment names it. Both checks run under the runtime lock.

## Sessions on a provider

A Claude Code session can run on any provider with an `anthropic_url`. The agent is still `claude`, so its hooks, prompt cards, message delivery, plan approval, journal and hand-off all work as on the plan. Codex sessions on a provider come later. A codex spawn with `--provider` is refused, and a codex spawn ignores an environment's `default_provider`.

Pi sessions use Pi's own providers, not the devbox provider registry. Pi reads its login from its own auth store and its custom providers from Pi's `models.json`; devbox never copies a key or provider record into a Pi launch. A Pi spawn with `--provider` is refused, and an environment's `default_provider` does not apply to it.

```sh
devbox spawn --provider opencode-go --prompt "..."               # the provider's default model
devbox spawn --provider openrouter --model z-ai/glm-5 --prompt "..."
devbox spawn --provider plan --prompt "..."                      # the Claude plan, over a default_provider
```

`--provider` is also a field of `session_spawn` and `POST /api/spawn`, and `devbox succeed` and `session_succeed` take it too.

On the dashboard, **New session** has an Agent choice (None for a shell, Claude, Codex, or Pi when the target supports it) and, for an agent, Provider and Model fields. The provider starts at the environment's default. A shell is `POST /api/sessions` and an agent a top-level `POST /api/spawn`. A PM's **New child…** form has the same Provider and Model fields, starting at the parent's environment's default, never the parent's provider. The Provider field has only the harness's own login for Codex and Pi, and Effort shows on the plan and for Codex and Pi; Pi also offers `off`. The harness descriptions come from `GET /api/harnesses?environment=NAME`. A card for a session on a provider shows the provider and model, and its context against the model's window.

### Pi's own providers

A Pi session runs on Pi's login and model catalog. devbox passes only the selected model (`provider/model`) and thinking level (`--thinking`), never a devbox provider key or URL. The New session form lists only models from Pi providers that Pi reports ready with `pi auth check --provider <id> --json --no-refresh` (never reading or returning key values): OpenRouter, and the Claude bridge when it is configured and ready. A missing bridge only removes bridge models. Models without a price have no cost shown from the provider list; Pi's own transcript cost is used for usage.

Pi needs at least 1.12.0, the first release with the extension events devbox uses. devbox neither installs nor upgrades Pi. On a remote target, the helper must announce the `pi` feature and the extension and bridge versions devbox bundles; an older helper refuses a Pi launch or model list and asks for `devbox env bootstrap`.

### Which provider a session gets

1. The provider the spawn names. `plan` means the Claude plan. It is a reserved word, so no provider can have the id `plan`.
2. The `default_provider` of the environment the session starts in.
3. The Claude plan.

A child never inherits its parent's provider. A PM on a provider spawns plan children unless it passes `--provider` or the environment has a default. A successor (`devbox succeed`) carries on with the provider its session was spawned on, unless `--provider` names another one or `plan`. A plan session's successor stays on the plan. A successor is refused, and starts nothing, when the provider's Settings entry has been removed or no longer has the URL and key reference the session was spawned with (see [Restarts and reconnects](#restarts-and-reconnects)).

The spawn is refused, and no session is made, when:
- the id is unknown
- the provider has no `anthropic_url`
- it has no `model` and the spawn passes no `--model`
- the model id isn't valid
- its [spending limit](#spending-limit) is reached
- the key can't be read

The error is the one from the failure table above, naming the reference. A `bao:` key is read in the environment the dashboard's OpenBao or Vault login lives in (see [Which login reads a `bao:` key](#which-login-reads-a-bao-key)), so it works for a session there, and is refused for a session anywhere else. A remote environment whose helper is too old is refused too (see [Remote environments](#remote-environments)).

### Models and effort

On a provider, `--model` is any of the provider's model ids, such as `z-ai/glm-5` or `qwen3:32b`. That is 1 to 128 letters, digits and `._:/@+-`, starting with a letter or digit. The `opus|sonnet|haiku` aliases are for the plan. Without `--model` the session runs the provider's `model`. `--model auto` picks one, as below.

The model goes to Claude Code through the environment, never as a `--model` flag. `--effort` isn't passed, since a provider model may not support it, and the spawn's `warning` says so.

### Automatic model

`--model auto` starts the session on a low-cost model from the provider's [model list](#model-lists). It works wherever a session starts: `devbox spawn`, `devbox succeed`, the MCP tools and the API. With `model = "auto"` a provider does it for every session that names no model. The gateway picks when the session starts and records the real model id, so a resume or a successor keeps that model. The spawn's reply names it, and `devbox spawn` prints it on stderr.

It needs a list with prices and benchmark scores, so for now `models = "openrouter"`. The candidates are the listed models that:

- your account can use. OpenRouter's public list has models that an account's provider, privacy or guardrail settings exclude, and every request to one fails. So the gateway asks `https://<host>/api/v1/models/user` with the provider's key, and keeps the answer for ten minutes.
- have a score of at least `auto_min_score`. The score is one public benchmark, [Artificial Analysis](https://artificialanalysis.ai)'s coding-agent index, as OpenRouter lists it. It doesn't say how a model does on your work.
- cost at most `auto_max_cost` for a typical small ticket: 500k tokens of new input, 4.5M of cached input and 40k of output. Without a cache price, cached input pays the full price. This is an estimate, not a cap on what a session spends: set a [spending limit](#spending-limit) for that.
- have a price, and aren't a `~` alias, a `:free`, `:batch` or `:tee` variant, or a router
- aren't in `auto_never`, and aren't Claude models unless `auto_claude` is on
- don't expire within 7 days

From the cheapest candidate up, devbox keeps a model only when it scores at least `auto_min_gain` points above the last one kept, and picks the last one kept.

`devbox models [--provider ID] [--environment NAME] [--json]` lists the candidates, with `*` on the one picked now. The MCP tool `provider_models` returns the same. Run them inside a session. Without `--provider` they use the environment's default provider if devbox can pick on it, else the only provider it can pick on.

In the dashboard, on an OpenRouter provider:

- **Settings > Providers > Edit** has a **Model choice** part: **Sessions start with** (**Fixed model** or **Automatic**, which replaces the fixed model) and the limits. An empty limit follows the default. The limits also count with a fixed model, for a session started with `auto`.
- **Models that fit** on the provider's row lists the candidates with the saved limits and marks the one picked now.
- In **New session** and **New child**, the first model suggestion is **Automatic**, with the model it would pick now. If nothing can be picked, the field says why.

How it behaves:

- The limits are the gateway's, also for a session on a remote environment, and are read at each pick. A changed limit counts for the next session.
- If no model fits, or the model list or the account's list can't be read, the session is refused with the reason before anything is created. It never starts on the Claude plan instead.
- The key goes only to the provider's own host, with no redirect followed, and isn't cached, logged or returned. A `bao:` key whose login lives on a remote environment is read, and the request made, by that environment's helper. It needs the `provider-account-models` feature (`devbox env bootstrap`). A provider on a remote environment's `localhost` can't be asked, so `auto` is refused there.
- A model you name is always used, also one in `auto_never`.
- Without a `small_model`, background work runs on the picked model too.
- The pick doesn't look at the context. A small one gives the [compaction](#compaction) warning.

### The session's environment

| Variable | Value |
| --- | --- |
| `ANTHROPIC_BASE_URL` | `anthropic_url` |
| `ANTHROPIC_AUTH_TOKEN` | the key (`NO_KEY` for `none`), sent as `Authorization: Bearer` |
| `ANTHROPIC_API_KEY` | empty. A key here makes Claude Code ask "use this API key?" and stall the session. |
| `ANTHROPIC_MODEL`, `CLAUDE_CODE_SUBAGENT_MODEL`, `ANTHROPIC_DEFAULT_OPUS_MODEL`, `ANTHROPIC_DEFAULT_SONNET_MODEL` | the model, so subagents, `model: sonnet` in agent files and `/model opus` stay on the provider |
| `ANTHROPIC_DEFAULT_HAIKU_MODEL`, `ANTHROPIC_SMALL_FAST_MODEL` | `small_model`, or the model. Titles, the auto-mode check and prompt suggestions use it. |
| `CLAUDE_CODE_AUTO_COMPACT_WINDOW` | the compaction window, below |

These replace any `ANTHROPIC_*` value the gateway runs with. The key is only in the agent's process environment, never in `spawn.json`, `resume.json`, the layout, the prompt file or a log. devbox doesn't set `CLAUDE_CONFIG_DIR`, and nothing touches your stored Claude login. Claude Code 2.1.358 writes no `customApiKeyResponses` entry for these sessions. `tests/fixtures/hooks/claude-2.1.358-provider/` has the recording that shows this.

`spawn.json` and `resume.json` record `provider`, `base_url`, `key_ref` and `small_model`. The gateway's own entry for the session keeps the same fields and the model. That entry is what succession and a remote session's resume read.

### Remote environments

A session in a remote environment (ssh, or the workers pod) runs on a provider the same way. The provider's entry lives in the gateway's Settings, not the target's.

- The gateway reads the key: an `env:` reference from the gateway's environment, a `keychain:` one from its Keychain, a `bao:` one with the gateway's login. It sends the key to the environment's helper with the `spawn` request, and the helper puts it in the pane's environment only. A `bao:` key whose login lives in that environment (the two-pod Kubernetes layout) is read by the helper instead, with the address, namespace, label and Kubernetes role the gateway sends; the key never crosses the connection then.
- The helper needs the `provider-session` feature. An older one is refused with `The helper on <environment> cannot run sessions on a model provider; update the target helper (devbox env bootstrap)`, and the session made for the spawn is ended.
- The target's `spawn.json` can be written by the session's agent, so it is never used for the provider. On every reconnect and gateway restart, the gateway sends `ensure-session` the provider from its own entry, checked against Settings again, with the key read again. A plan session's `ensure-session` says so, and the helper then ignores any provider the target's record names.

### Compaction

Claude Code doesn't know a provider model's context and assumes 1M tokens. The model's context is therefore the smaller of the one its [model list](#model-lists) gives and the provider's `context`, or whichever of the two is set. The spawn waits up to 5 seconds for the list, which is usually cached. A provider's `autocompact` value, when set, replaces the role setting (`sessions.autocompact` for a worker, `sessions.autocompact_pm` for a PM); empty follows the role setting as before. The result is then capped at the model's context, so an `auto` or low-cost pick with a smaller window narrows it. `off` leaves Claude Code's own window, still capped at a known context. Claude Code keeps its own autocompact buffer inside that window, so devbox adds no headroom. Claude Code also raises a window under 100k tokens to 100k. The value is read at spawn and kept with the session: a change reaches new sessions only, and a resumed session keeps the window it was spawned with. Existing providers without `autocompact` keep following the session setting.

- With a context under 100k, the spawn warns that the session will run past it before compacting.
- With no context from either source and no window (the role setting off, or the provider set to `off`), the spawn warns that the session won't compact before the provider refuses a long conversation.

### Usage and billing

A session's tree node and session entry carry `provider: {id, label, model, billing}` (`null` on the plan), local and remote alike. It comes from the provider the gateway's own entry keeps, never from `spawn.json`, which the agent can write. Its usage chip gets the model's window from the model list, and the share of it in use. How the provider bills decides whether the chip shows a cost:

| `billing` | Providers | Cost |
| --- | --- | --- |
| `per_token` | `openrouter`, `opencode` pay-as-you-go | from the model list's prices. Cache writes are priced as input and cache reads at the read price, or the input price when the list has none. |
| `subscription` | `opencode` with `/go/` in the URL (OpenCode Go) | none: tokens only |
| `none` | `ollama`, `generic`, no `models` | none: tokens only |

A provider session is never priced as a Claude model, even when its model id names one. Until its provider's list is cached, the chip shows no window and no cost. The status hub then reads the list in the background, two providers at a time and 15 seconds each at most. A provider whose list can't be read is asked again after a minute, then after twice the previous wait, up to 15 minutes.

### Spending limit

A provider with `models = "openrouter"` can have a spending limit per day, week or month. devbox checks it when a session starts:

| Spent | A new session |
| --- | --- |
| under 80% | starts |
| 80% to under 100% | starts, with a warning that has the amounts and the reset time |
| 100% or more | is refused before anything is created. It never falls back to another provider: raise the limit, or name another provider or `plan`. |
| can't be read | starts, with a warning that gives the reason |

The check covers every way to start a session: the dashboard, `devbox spawn`, the MCP tool and the API. A successor (`devbox succeed`) is never refused for the limit; it starts with the warning. Resuming, reconnecting or restarting a session checks nothing.

When a running session's provider reaches its limit, devbox tells the session and its PM, once per period. It looks every five minutes. The session's message is quiet, because waking it would spend more. The PM's message is urgent and names its sessions on that provider, or quiet when the PM runs on it too. A raised limit that is reached again is told again.

**It is not a hard cap.** A running session isn't stopped, and sessions started at the same moment can all pass just under the limit. For a hard cap, set a limit on the key at OpenRouter as well. Settings shows that limit under the bar.

The spend comes from OpenRouter (`https://<host>/api/v1/key`, asked with the provider's own key):

- It counts everything the key was used for, also outside devbox. Use a key of its own for devbox to count only devbox.
- Spend through your own provider keys at OpenRouter (BYOK) is not counted.
- Days start at 00:00 UTC, weeks on Monday and months on the 1st.
- A reading is kept for a minute, and never past a reset. A changed limit counts at once.
- A `bao:` key whose login lives on a remote environment is read, and the request made, by that environment's helper. It needs the `provider-spend` feature (`devbox env bootstrap`).

Without a limit devbox asks for no spend at all.

### Model lists

The New session and New child forms fill their Model field from the provider's model list. `models` names where it comes from. The first three list their models without a key, and devbox sends them none for it. The [automatic model](#automatic-model) makes a request of its own, with the key:

| `models` | Read from | Listed |
| --- | --- | --- |
| `openrouter` | `https://<host>/api/v1/models` | models with `tools` in `supported_parameters` that OpenRouter serves on its Messages endpoint. Context and per-token prices. A model priced at 0, such as a `:free` one, shows as `free` in the Model field. |
| `opencode` | `anthropic_url` without its trailing `/anthropic`, plus `/v1/models` | `chat` models whose `capabilities.tools` is supported. Context and prices per 1M. A model served on the Responses API is for Codex, the others for Claude Code. Free models are listed, and the Model field shows them as `free`. |
| `ollama` | `<anthropic_url>/api/tags`, then `/api/show` for each model, four at a time | models whose capabilities include `tools`. The model's maximum context (`<family>.context_length`), which can be more than the `num_ctx` it runs with: set `context` for that. No prices. |
| `generic` | `<anthropic_url>/v1/models` | every id. The reply says nothing about tools, context or price. [A URL that needs a key](#a-list-that-needs-the-key) is asked again with it. |
| empty | — | nothing: the Model field takes any text |

A list is cached on the gateway for ten minutes per provider, and a Settings edit to the provider's URLs, `models` or `key` reads it again. A list that can't be read in 10 seconds isn't cached: the form shows the error, lets you type the model and offers Retry. 

#### A provider on a remote target's localhost

On a remote environment, a provider whose URL is on `localhost` or a loopback address is on the target, not the gateway, so the environment's helper reads the list there (the `provider-models` operation). The gateway opens a connection of its own for it, so a slow provider doesn't hold up a session's status. The list is cached for that provider and target, and the same list sets a session's [compaction window](#compaction) and [usage chip](#usage-and-billing). The helper reads loopback URLs only, without a proxy, and follows no redirects.

The form takes any text, shows why and offers Retry when:

- the helper is older than the `provider-models` feature (`devbox env bootstrap <environment>`)
- the target is offline or doesn't answer in 10 seconds
- the provider on the target can't be read

For a session whose environment now names another host or cluster, no list is read, so its chip has no window. The chip's list is read only while such a session is connected.

### A list that needs the key

When a `generic` URL answers 401 or 403, the gateway reads the provider's key, as a spawn does, and asks once more with `Authorization: Bearer`. For a list on a remote target, the gateway sends the key to the helper for that second ask, or the reference when it is a `bao:` key whose login lives on that environment. No other source and no other status gets the key. It is not cached, logged or returned. The 10 seconds cover both requests and the key read.

The list stays free text, with the reason as its error, when:

- the endpoint refuses the key (`HTTP 401 with the provider's key`)
- the reference doesn't resolve
- the key is a `bao:` reference and the dashboard login lives on a remote environment, other than the one whose helper reads the list

### Restarts and reconnects

When devbox recreates a provider session's terminal (a gateway restart, or opening a session whose Zellij session is gone), it reads the key again. The session's own agent can write its `spawn.json`, so devbox takes only the provider id and model from it, and for a remote session it uses the gateway's entry instead (see [Remote environments](#remote-environments)). The URL and key reference come from the provider's Settings entry, and must equal the ones recorded at spawn time. The one exception is a key moved from the personal path to [devbox's own path](#devboxs-own-path): it is still the same provider's key. If the entry was removed or changed, or the record names another URL or reference, devbox reads no key. This is so a rewritten record can't have a key sent to a URL you never configured, and a session never moves to a changed entry without you knowing. If the record doesn't match, the key can't be read, or the record is damaged, the main pane starts no agent. It shows `devbox: could not resume <session> on provider <id>: <reason>` and a shell, and the gateway log has the same line. A provider session is never resumed on your Claude login. Fix the key or the entry, then kill and respawn the session, or restart devbox. Attaching to a running local session reads no key. If a remote session's `ensure-session` doesn't get through and its Zellij session is gone, the helper's attach checks the target's record against the target's own Settings, which normally have no providers, so the pane shows the same line and starts no agent.

### Limits

- No Claude-only features, such as hosted web search, and no prompt caching where the provider has none (Ollama).
- How well a model uses tools is up to the model.
- Claude Code's banner shows `API Usage Billing` for a session on a provider.

## Checking a provider

Before a provider carries a PM or a worker, run `scripts/provider_check.py` by hand. It spawns a throwaway agent on the provider and drives a fixed scenario. CI never runs it: it calls a real model and costs money.

```sh
python scripts/provider_check.py --provider glm --agent claude                    # comms, the PM role
python scripts/provider_check.py --provider glm --model z-ai/glm-5 --agent claude --scenario worker
python scripts/provider_check.py --provider glm --agent codex --price-in 0.6 --price-out 2.2
```

`--provider` is an id from Settings, Providers (the key is read the usual way). `--model` overrides the provider's model. `--price-in` and `--price-out` are USD per million tokens; without them the cost shows only for a model devbox has prices for, and `n/a` otherwise. `--timeout` limits the agent run (default 600 seconds) and `--json` prints the report as JSON.

Everything runs on temporary state: a throwaway `HOME`, config dir, `DEVBOX_STATE_DIR` and `DEVBOX_CONFIG`, and a stub `DEVBOX_SOCKET` that records the session's `msg send` and spawn calls and starts no child. Your own `~/.config/devbox` is read only for the provider entry. The agent gets only `PATH`, `LANG`, `LC_*`, `TERM` and `TMPDIR` from your shell, plus the temporary paths and the provider's settings, so `GH_TOKEN`, `BAO_ADDR` and cloud credentials never reach the model. The key reaches the agent through its environment and is written to no file.

Scenarios:

- `comms` (the PM role): two devbox messages wait for the session. It must read both through its hooks, answer the question in one with `devbox msg send`, and spawn a child with the MCP spawn tool on the provider and model the prompt names.
- `worker` (the PR-worker role): in a scratch git repo it must fix a file, run the test until it passes, and commit.

The report lists each step as `pass` or `FAIL`, then turns, input and output tokens, cost and wall time. The first step, `provider answers`, sends one small request, so a wrong URL, key or model fails there before any agent starts. The exit status is 1 when any step fails. A step that fails in `comms` names what the model got wrong: `reads both messages` (hooks or the inbox tool went unused), `replies with the code word` (it did not read, or did not answer), `spawns a child on the named provider and model` (it ignored or changed the names). The token count of a Claude session includes cache reads and writes.

With `--agent codex` the script builds the `-c model_provider` and `-c model_providers.<id>.*` flags itself (`wire_api="responses"`), so a provider can be tried on Codex before devbox spawns Codex on one. Codex uses the provider's `responses_url` (Claude uses `anthropic_url`), and the first step probes `<responses_url>/responses`. A provider without the URL the agent needs, or without a fixed model when `--model` is not given, exits with a message.

## API

These are the interfaces that model lists, spawning and the session picker build on.

### Python

`devbox.store.providers` (standard library only, part of the helper bundle):

- `load() -> {id: config}`: every valid provider, with `local.toml` entries replacing `config.toml` ones.
- `get(id) -> config | None`: one provider with defaults filled in (`label` falls back to the id, `small_model` to `model`).
- `parse_ref(ref) -> ('bao', path, field) | ('env', var) | ('keychain', service) | ('none',) | None`: `None` means no key yet. Anything else raises a `ValueError` that doesn't contain the value.
- `personal_ref(id)` and `own_ref(id)`: the references a pasted key is saved under, at the user's path and at devbox's own (`''` without one). `is_own(ref)`, and `same_key(id, one, other)`: whether two references are the key before and after a move. `keychain_service(id)`: the Keychain service it is saved as.
- `PRESETS`, `ID`, `SOURCES`, `FIELDS`, `LIMIT_PERIODS`, `LIMIT_SOURCES`, `AUTO`, `AUTO_SOURCES`, `AUTO_FIELDS`, and `can_choose(config)`: whether devbox can pick a model on a provider.
- `describe()`, `save(id, config, base_version=None)`, `remove(id, base_version=None)`, `validate(id, config)` and `Conflict`, used by the Settings routes.

`devbox.secrets.key_ref` (standard library only, part of the helper bundle, runs on Python 3.10):

- `resolve(ref, bao=None) -> str`: the key. This is the only function that returns one. It raises `KeyMissing` when the reference is valid but nothing is stored there, and `KeyRefError` (a `RuntimeError`) for any other failure. Both messages are the ones in the table above. `none` resolves to the placeholder `NO_KEY`.
- `Bao(addr, namespace, label, role, provider_path)`: one server as `~/.vault-token` and the pod's service account see it. `from_request(secrets_config.for_helper())` makes the gateway's.
- `check(refs, bao=None) -> {ref: {'state': 'found'|'missing'|'none'|'error', 'detail': str}}`. A `bao:` reference also has `login`: `'user'` or `'service'`.
- `write_pasted(id, key, bao=None) -> ref`: to devbox's own path when it has one, else `write_personal(id, key, bao=None) -> ref`. `move_to_own(id, bao) -> ref`, `remove_personal(id, bao)`, and `write_keychain(id, key) -> ref`.
- `operation(request)`: the `provider-key` helper operation (`action` `check` with `refs`, or `write` with `provider` and `key`, `move` or `remove-personal` with `provider`, plus `addr`, `namespace`, `label`, `role` and `provider_path`).

`devbox.runtime.provider_models` (gateway only):

- `async list_models(id, timeout=10, login_remote=None, target=None)`: the [model list](#model-lists), cached. Raises `KeyError` for an unknown id. `target` is what `Runtime.model_target(config, environment)` returns for a list on a remote target.
- `cached(id, config, model, target=None)`: the cached entry for one model, plus `billing`, or `None`. It never fetches.
- `for_agent(result, agent)`, `billing(config)`, `loopback(config)`.

`devbox.runtime.model_choice` (gateway only):

- `choose(listed, config, account)`: `{pick, candidates: [{id, cost, score, context, worth, pick}], limits, score_source, reason?}`, the [automatic model](#automatic-model) for a `list_models` answer, a Settings entry and an `account_models.usable` answer. It reads nothing itself. `Runtime.model_choice(id, config, environment)` reads both lists first.

`devbox.runtime.model_sources` (standard library only, part of the helper bundle): each source's parser and URL, and `fetch(source, base_url, key=None)`, the `provider-models` helper operation.

`devbox.runtime.provider_spend` (gateway only):

- `async status(id, config, helper=None)`: the spend against the [limit](#spending-limit), cached for a minute. `Runtime.provider_spend(id, config, environment)` calls it, and returns `None` without a limit.
- `message(id, config, spend)`: what a spawn says about it, or `''`.

`devbox.runtime.account_models` (gateway only):

- `async usable(id, config, helper=None)`: `{ids}` of the models the provider's account can use, cached for ten minutes, or `{error}`. `Runtime.model_choice(id, config, environment)` calls it and picks from them.

`devbox.runtime.spend_sources` (standard library only, part of the helper bundle): the reply's parser, the UTC windows, and `fetch(base_url, key)`, the `provider-spend` helper operation.

Code that runs a session with a provider resolves the key at spawn time and passes it only in the agent's process environment. It must not write the key into session metadata or an env dump.

### HTTP

| Route | Who | What |
| --- | --- | --- |
| `GET /api/providers` | dashboard | `{providers: [{id, config, source, shadows, error?, key_state, movable}], version, presets, secrets: {available, label, keychain, provider_path}}`. `movable` is true when the key can move to devbox's own path. `source` is `dashboard` or `config file`. `key_state` is `check`'s answer for the row's reference. `?keys=0` skips the key checks, which can take seconds, and gives `key_state: null`. |
| `PUT /api/providers/{id}` | dashboard user action | The body is the fields plus `base_version`, and optionally `api_key` (a pasted key, saved to devbox's own path or the personal path and replaced by its reference). With `api_key_store: "keychain"` it goes to the Keychain instead; refused off macOS. `?create=1` returns 409 if the id exists. Returns the listing. |
| `GET /api/providers/{id}/models?agent=&environment=` | dashboard | `{models: [{id, context, price_in, price_out, price_read, protocol, score, expires}], billing, source, free_text, reason?, error?, auto?}`. Prices are USD per million tokens, `null` when unknown. `agent=codex` keeps the models served on the Responses API, and any other agent keeps the rest. With `id=pi` and `agent=pi` it returns Pi's own configured models instead (`source: "pi"`, ids `provider/model`, `protocol: "pi"`, from OpenRouter and the Claude bridge providers that Pi reports ready); another devbox provider named `pi` still works for Claude and Codex. `free_text` means the Model field takes any text: there is no list, it is empty, or it couldn't be read (`error`). `reason` says why a provider has no list. `auto` is what the [automatic model](#automatic-model) would be now (`model_choice.choose`), for Claude Code on a provider devbox can pick on. 404 for an unknown id unless it is the `pi` case above. |
| `GET /api/providers/{id}/spend?environment=` | dashboard | `{limit, period, resets_at, level, spent, key_limit, message, error?}`, or `{limit: null}` without a [limit](#spending-limit). `level` is `ok`, `warn`, `reached` or `unknown` (`error` says why). Amounts are USD and `resets_at` is epoch seconds. `key_limit` is `{limit, remaining, reset}` for a limit set on the key at the provider, or `null`. `message` is what a session started in `environment` would be told. 404 for an unknown id. |
| `POST /api/providers/{id}/move-key` | dashboard user action | `{base_version, remove_old}`: moves the key to [devbox's own path](#devboxs-own-path). Returns the listing with `moved: {ref, old_copy, detail}`. `old_copy` is `removed` or `kept`, and `detail` says why a copy you asked to delete was kept. 400 if there is nothing to move, 409 on a stale version. If the key was copied but the provider could not be saved, the 503 error says so. |
| `DELETE /api/providers/{id}?base_version=` | dashboard user action | Removes a `local.toml` entry. Refused for a `config.toml`-only entry or one an environment names. Returns the listing. |

`version` is a hash of the merged `[providers]` tables. A write whose `base_version` is stale gets 409 with the current listing. The order of a save with a pasted key is: validate, check the version, write the key, save the reference. If the last step fails, the 503 error says the key was saved to your path and the provider was not.
