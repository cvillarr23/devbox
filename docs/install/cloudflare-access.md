# Cloudflare Access

Running the gateway behind Cloudflare Access, with `DEVBOX_AUTH_MODE=cloudflare-access`. The gateway then checks the Access JWT on every request itself; the details are in the [configuration reference](../reference/configuration.md).

A dashboard used only by people needs one Access application, with an email policy. A telemetry collector is also called by programs: other gateways push to it, and Grafana may read from it. They get in with an Access **service token**, and that token should reach nothing but its own route.

## The applications

Create one self-hosted application for each row, all on the gateway's hostname:

| Application | Domain and path | Policy | Needed |
|---|---|---|---|
| Dashboard | `devbox.example.com`, no path | **Allow**, by email. No service token | Always |
| Stats push | `devbox.example.com/api/stats/push` | **Service Auth**, including the senders' service token | When other installs push to this gateway |
| Stats export | `devbox.example.com/api/stats/export` | **Service Auth**, including Grafana's service token | When Grafana reads from this gateway |

Access uses the application with the most specific path, and that application [inherits nothing](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/app-paths/) from the one above it. So the dashboard keeps its email policy unchanged, and the two stats paths admit only their service tokens.

- **Use a separate service token for senders and for Grafana.** Then a token leaked from a sender can't reach the export.
- **Name the token in the policy.** Don't use "Any Access Service Token", which admits every service token in the account.
- **Use the exact paths, with no `*`.** `/api/stats/export*` would also cover `/api/stats/export-token`, a dashboard route.
- **Never add a service token to the dashboard's application.** The gateway refuses a service token on every other route, but Access should stop it first.

## The gateway

List the AUD tag of every application you created, separated by commas:

```sh
DEVBOX_AUTH_MODE=cloudflare-access
DEVBOX_ACCESS_TEAM_DOMAIN=myteam.cloudflareaccess.com
DEVBOX_ACCESS_AUD=<dashboard AUD>,<stats push AUD>,<stats export AUD>
DEVBOX_ACCESS_EMAILS=me@example.com   # optional; doesn't affect service tokens on the two stats routes
```

Restart the gateway after a change. It answers 401 `Authentication required` to a request from an application whose AUD isn't listed, even when Access let the request through.

## What the callers send

Each caller sends its Access service token and its devbox token. Access checks the first, and the gateway checks the second.

| Caller | Access headers | devbox token |
|---|---|---|
| A paired install | `CF-Access-Client-Id`, `CF-Access-Client-Secret` | push token, `Authorization: Bearer dbxp_…` |
| Grafana | `CF-Access-Client-Id`, `CF-Access-Client-Secret` | export token, `Authorization: Bearer dbxe_…` |

A sender takes the service token when you pair it, with `--access-id` and `--access-secret-file` or in Settings ([pairing an install](../guide/usage.md#pairing-an-install)). For Grafana, the headers go in the datasource ([reading the numbers from Grafana](../guide/usage.md#reading-the-numbers-from-grafana)).

## Check it

With the senders' service token in `$ID` and `$SECRET`:

```sh
access() { curl -sS -o /dev/null -w '%{http_code}\n' -H "CF-Access-Client-Id: $ID" -H "CF-Access-Client-Secret: $SECRET" "$@"; }
access https://devbox.example.com/                        # stopped by Access
access https://devbox.example.com/api/sessions            # stopped by Access
access https://devbox.example.com/api/stats/export        # stopped by Access: this is Grafana's route
access -X POST https://devbox.example.com/api/stats/push  # 401 from the gateway: no push token
```

"Stopped by Access" is a 403, or a 302 to the team's login page. A 401 can come from Access or from the gateway, so look at the body (drop `-o /dev/null`): the gateway's is JSON, `{"error": …}`. The gateway's JSON on any of the first three means that the token is in the wrong policy. With Grafana's token, the export answers 401 from the gateway and the other three are stopped.

On the push, `Authentication required` means that the push application's AUD isn't in `DEVBOX_ACCESS_AUD`. Any other error means that the request reached the push route itself.

## The doctor's warning

`devbox doctor` on the collector adds a line to `telemetry.warnings` when `DEVBOX_ACCESS_AUD` lists only one application while collecting is on or an export token exists. The stats routes then either share the dashboard's application or can't be reached.

No warning doesn't mean the setup is right. The gateway can't see Access policies or which application an AUD belongs to, so check with the commands above.
