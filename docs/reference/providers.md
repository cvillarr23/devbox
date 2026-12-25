# Model providers

A provider is a named model service a session can use instead of your Claude plan or Codex login, such as OpenRouter, OpenCode or Ollama on your own machine. devbox keeps a list of them under `[providers.<id>]` in `config.toml` and `local.toml`. Each entry holds a **reference** to its key, never the key itself.

This page covers the registry and key references: what you can store, where keys live, and the API that model lists, spawning and the session picker use. Settings > **Providers** is where you add, edit and remove providers.

## What devbox never does with a key

- It never writes a key to `config.toml`, `local.toml`, the environments files, session metadata or the state directory. Those files hold only a reference.
- It never logs a key, puts one in an error message, or returns one from an API, a helper operation or the Settings page. The audit line for a save names the provider id and its reference.
- It never echoes a value that failed to parse as a reference, because that value may be a key someone pasted into the wrong field.
- A key pasted on the Settings page goes to your own OpenBao or Vault path once. From then on only its reference is used.

## Fields

```toml
[providers.openrouter]
label = "OpenRouter"                          # shown in pickers; default: the id
anthropic_url = "https://openrouter.ai/api"   # Anthropic Messages API base URL, for Claude Code
responses_url = ""                            # OpenAI Responses API base URL, for Codex
key = "env:OPENROUTER_API_KEY"                # a reference: bao:<path>#<field>, env:<VAR> or none
models = "openrouter"                         # where the model list comes from
model = "z-ai/glm-5"                          # the model sessions start with
small_model = ""                              # quick background work; default: model
context = 200000                              # context window in tokens; default: the agent's own
```

| Field | Rules |
| --- | --- |
| id (the table name) | Lowercase letters, digits, `-` and `_`, starting with a letter or digit, up to 64 characters. Environments and sessions refer to a provider by its id. |
| `anthropic_url`, `responses_url` | `http` or `https` URLs, checked like the URL settings. At least one is required. A provider without `anthropic_url` can't run Claude Code, and one without `responses_url` can't run Codex. |
| `key` | A reference (below). Empty means no key yet. Such a provider is listed with a **No key** badge. |
| `models` | One of `openrouter`, `opencode`, `ollama` or `generic` (`GET /v1/models`). Leave it empty to type model names. |
| `label`, `model`, `small_model` | One line, up to 200 characters. |
| `context` | A positive whole number. |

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

## Key references

| Reference | Meaning |
| --- | --- |
| `bao:<path>#<field>` | The `<field>` of the KV v2 secret at `<path>` in the configured OpenBao or Vault server (`[secrets]`), read with your dashboard login. The path starts with the mount, for example `bao:secret/team/llm#api_key`. A part may be `{entity}`, which is replaced by your token's identity entity id. |
| `env:<VAR>` | The variable `<VAR>` in the gateway's environment. The Settings page also accepts a bare `VAR`. |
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

### Where `bao:` references are read

- With the gateway's own OpenBao login (a native install, or a container whose sessions run locally), the gateway reads `~/.vault-token` itself.
- When the dashboard login lives on a remote environment (the two-pod Kubernetes layout), the gateway sends the check or the write to that environment's helper as the `provider-key` operation, together with the address, namespace and label. The key is read there and never sent back. A helper older than the `provider-key` feature gets a **Key error** badge and a save error telling you to run `devbox env bootstrap <environment>`.
- `env:` references always read the gateway's environment.

### Failure messages

Each message names the reference and what to do, and never the key:

| Situation | Badge | Message (after `<reference>: `) |
| --- | --- | --- |
| `env:` variable unset | No key | `VAR is not set in the gateway's environment; set it and restart devbox` |
| No key yet | No key | `this provider has no key yet; add one in Settings, Providers` |
| Nothing at the path | No key | `nothing is stored at <mount><path> yet` |
| Field missing | No key | `<mount><path> has no <field> field` |
| Not logged in | Key error | `not logged in to OpenBao: log in from the dashboard` |
| Login expired | Key error | `the OpenBao login has expired: log in again from the dashboard` |
| Policy refuses | Key error | `permission denied reading <mount><path>: check your OpenBao policy` |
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

## API

These are the interfaces that model lists, spawning and the session picker build on.

### Python

`devbox.store.providers` (standard library only, part of the helper bundle):

- `load() -> {id: config}`: every valid provider, with `local.toml` entries replacing `config.toml` ones.
- `get(id) -> config | None`: one provider with defaults filled in (`label` falls back to the id, `small_model` to `model`).
- `parse_ref(ref) -> ('bao', path, field) | ('env', var) | ('none',) | None`: `None` means no key yet. Anything else raises a `ValueError` that doesn't contain the value.
- `personal_ref(id)`: the reference a pasted key is saved under.
- `PRESETS`, `ID`, `SOURCES`, `FIELDS`.
- `describe()`, `save(id, config, base_version=None)`, `remove(id, base_version=None)`, `validate(id, config)` and `Conflict`, used by the Settings routes.

`devbox.secrets.key_ref` (standard library only, part of the helper bundle, runs on Python 3.10):

- `resolve(ref, bao=None) -> str`: the key. This is the only function that returns one. It raises `KeyMissing` when the reference is valid but nothing is stored there, and `KeyRefError` (a `RuntimeError`) for any other failure. Both messages are the ones in the table above. `none` resolves to the placeholder `NO_KEY`.
- `Bao(addr, namespace, label)`: one server as `~/.vault-token` sees it. Pass `secrets_config.addr()`, `.namespace()` and `.label()` on the gateway.
- `check(refs, bao=None) -> {ref: {'state': 'found'|'missing'|'none'|'error', 'detail': str}}`.
- `write_personal(id, key, bao=None) -> ref`.
- `operation(request)`: the `provider-key` helper operation (`action` `check` with `refs`, or `write` with `provider` and `key`, plus `addr`, `namespace` and `label`).

Code that runs a session with a provider resolves the key at spawn time and passes it only in the agent's process environment. It must not write the key into session metadata or an env dump.

### HTTP

| Route | Who | What |
| --- | --- | --- |
| `GET /api/providers` | dashboard | `{providers: [{id, config, source, shadows, error?, key_state}], version, presets, secrets: {available, label}}`. `source` is `dashboard` or `config file`. `key_state` is `check`'s answer for the row's reference. |
| `PUT /api/providers/{id}` | dashboard user action | The body is the fields plus `base_version`, and optionally `api_key` (a pasted key, saved to the personal path and replaced by its reference). `?create=1` returns 409 if the id exists. Returns the listing. |
| `DELETE /api/providers/{id}?base_version=` | dashboard user action | Removes a `local.toml` entry. Refused for a `config.toml`-only entry or one an environment names. Returns the listing. |

`version` is a hash of the merged `[providers]` tables. A write whose `base_version` is stale gets 409 with the current listing. The order of a save with a pasted key is: validate, check the version, write the key, save the reference. If the last step fails, the 503 error says the key was saved to your path and the provider was not.
