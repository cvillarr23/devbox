"""Which secrets server devbox talks to (OpenBao or HashiCorp Vault) and how to address it.

Both speak the same HTTP API, so the provider only picks labels, the CLI name and defaults.
Values come from the [secrets] settings, which keep the older DEVBOX_BAO_* names as env aliases.
"""
import os

from devbox.store import settings_registry

LABELS = {'openbao': 'OpenBao', 'vault': 'Vault'}
CLIS = {'openbao': 'bao', 'vault': 'vault'}
# Where the trial cluster's OpenBao has always been; Vault has no such default.
DEFAULT_ADDRS = {'openbao': 'http://openbao.openbao.svc:8200'}


def provider(env=None):
    return settings_registry.get('secrets.provider', env)


def label(env=None):
    return LABELS[provider(env)]


def cli(env=None):
    return CLIS[provider(env)]


def addr(env=None):
    """The configured server address without a trailing slash, or '' when none is set."""
    return settings_registry.get('secrets.addr', env).strip().rstrip('/')


def namespace(env=None):
    return settings_registry.get('secrets.namespace', env).strip().strip('/')


def headers(token=None, env=None):
    """X-Vault-Token and X-Vault-Namespace, each only when it has a value; both servers read these names."""
    space = namespace(env)
    return {**({'X-Vault-Token': token} if token else {}), **({'X-Vault-Namespace': space} if space else {})}


def for_helper():
    """The server a remote helper reads provider keys at, the role it logs in with (empty: the helper's own) and
    devbox's own path for keys, as the `bao` of a request and as key_ref.from_request takes them."""
    return {'addr': addr(), 'namespace': namespace(), 'label': label(),
            'role': settings_registry.get('secrets.k8s_role').strip(),
            'provider_path': settings_registry.get('secrets.provider_path')}


def elevation_addr(env=None):
    """The address a session's own CLI would use (BAO_ADDR/VAULT_ADDR), else the setting, else the provider default.

    '' when nothing is set and the provider has no default."""
    env = os.environ if env is None else env
    names = ('VAULT_ADDR', 'BAO_ADDR') if provider(env) == 'vault' else ('BAO_ADDR', 'VAULT_ADDR')
    for name in names:
        if env.get(name, '').strip():
            return env[name].strip().rstrip('/')
    return addr(env) or DEFAULT_ADDRS.get(provider(env), '')
