"""Release version and helper protocol, shared by the gateway and the remote helper."""

from devbox.paths import APP_ROOT
from devbox.version import version  # noqa: F401  (callers and older helpers read release.version)

HERE = APP_ROOT
PROTOCOL = 2
# Written into the helper bundle by bootstrap: the content hash it was built from.
BUNDLE_STAMP = 'BUNDLE'
# Additions within a protocol, announced in `hello`: an older gateway ignores the list,
# and a newer one uses a feature only when the helper names it.
#   prompts: snapshot agents carry their pending prompt record (`agents[i].prompt`)
#   branch:  snapshot states carry the branch checked out in the session
#   answer:  the `answer` operation types a user's answer into a pending prompt
#   input:   the `input` operation types a user's line into an idle agent
#   typing:  `snapshot` carries the gateway's user-typing lease (`typing`), so the helper's nudges wait
#   usage:   snapshot states carry the Claude session's token usage (`usage`), read from its transcript
#   bao-token: the `bao-token` operation writes the dashboard's OpenBao token to the target's ~/.vault-token, or looks it up
#   hook-state: the `hook-state` operation stores the gateway's status, Needs-me items and [hooks] settings, which the helper's hooks inject
#   gh-token: the `gh-token` operation stores the gateway's GitHub token in the target's gh, looks it up, or logs out
#   signals: snapshot agents carry their harness `version` and hook `signals` (hook_signals), read from the pane files
#   secrets-namespace: the `bao-token` status sends the request's `namespace` as X-Vault-Namespace and words errors with its `label`
#   envelope: the `deliver` operation stores a message's `refs` and `rollup` (messages.envelope)
#   provider-key: the `provider-key` operation checks provider key references or saves a pasted key with the target's OpenBao login (key_ref)
#   telemetry: snapshot states carry the counters the session's code spooled (`telemetry`, counter_spool.take)
#   provider-session: `spawn` takes a provider's key (`key`, or `bao` to read it with the target's login) and `ensure-session` takes the session's provider (`provider_session`) from the gateway
#   keychain-ref: a provider record may hold a `keychain:` key reference, which the gateway resolves and sends the key of
#   ports:   snapshot states carry the TCP ports the session's processes listen on (`ports`, listen_ports); Linux only
#   pane-layout: the `panes` operation records the layout the session is created, resumed and restored with
#   git-status: the `remote.py git-status <session> <cwd>` command, the Git widget's read
#   archive: the `archive` operation moves ended sessions' folders to the target's sessions/.archive, each only while it still has the uid sent and its Zellij session is gone
#   take-unread: the `take-unread` operation returns a session's unread messages a page at a time and marks them read
#   provider-models: the `provider-models` operation reads a provider's model list on the target's localhost
#   upload:  the `upload` operation writes a chunk of a file the user uploads into the session's working directory, `upload-cancel` drops an unfinished one
#   provider-spend: the `provider-spend` operation reads what a provider's key has spent, with the key at a `bao:` reference only this home can read
#   provider-account-models: the `provider-account-models` operation lists the models such a key's account can use
#   provider-service-login: a `role` beside the OpenBao server in a request, and keys outside the personal path read with the target's own Kubernetes login (service_login)
#   provider-own-path: a `provider_path` beside the OpenBao server, whose keys only the target's Kubernetes login reads, and the `move` and `remove-personal` actions of provider-key
#   watch:   the `remote.py watch <session>` command shows a session read-only; listed only when the target's Zellij has `zellij watch`
#   gateway-read: its CLI relays `dotfiles status` and `stats` to the gateway; nothing is gated on it, the queue is generic
#   pi:      a Pi harness launch with the managed extension and lifecycle bridge (`pi-event`, `pi-boundary`), and the `pi-models` operation
FEATURES = ('prompts', 'branch', 'answer', 'input', 'typing', 'usage', 'bao-token', 'secrets-namespace', 'hook-state', 'gh-token', 'signals', 'envelope', 'provider-key', 'telemetry', 'provider-session', 'keychain-ref', 'ports', 'pane-layout', 'git-status', 'archive', 'take-unread', 'provider-models', 'upload', 'provider-spend', 'provider-account-models', 'provider-service-login', 'provider-own-path', 'gateway-read', 'pi', 'watch')
# The gateway accepts helpers of this protocol and the one before it, so rolling
# the gateway back alone keeps working.
SUPPORTED_PROTOCOLS = frozenset({PROTOCOL, PROTOCOL - 1})


def bundle():
    """Content hash of the helper bundle installed here, or None when this isn't one."""
    try:
        return (HERE / BUNDLE_STAMP).read_text().strip() or None
    except OSError:
        return None
