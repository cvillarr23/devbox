"""devbox's own OpenBao or Vault login: the Kubernetes service account of the pod it runs in.

Provider keys on a path that isn't the user's own are read with it, so they need no user login (key_ref picks
the login). Its token stays in this process's memory. ~/.vault-token, the user's login, is never read or
written here. Part of the helper bundle: standard library only, Python 3.10.
"""
import os
import threading
import time

from devbox.secrets import bao_elevate
from devbox.store import settings_registry

TIMEOUT = 10
# Seconds a token is replaced before it expires, so a read that has started with it can finish.
MARGIN = 60

_tokens = {}  # (addr, namespace, role, token file) -> (token, when to replace it)
_lock = threading.Lock()


def _now():
    return time.monotonic()


def role_or_own(role):
    """ROLE as the gateway sent it, else this machine's own `secrets.k8s_role`: in the two-pod layout only the
    workers pod knows the role bound to its service account."""
    return (role or settings_registry.get('secrets.k8s_role')).strip()


def available(role):
    """Whether this machine can log in as itself: a role and a projected token file."""
    return bool(role) and os.path.isfile(bao_elevate.jwt_path())


def token(addr, headers, role, label, refused=None):
    """(token, reused): the cached token while it lasts, unless it is REFUSED, else one from a new login. A failed
    login is a bao_elevate.ElevateError, which carries no token."""
    key = (addr, headers.get('X-Vault-Namespace', ''), role, bao_elevate.jwt_path())
    with _lock:
        cached, replace_at = _tokens.get(key, (None, 0))
        if cached and cached != refused and _now() < replace_at:
            return cached, True
        asked = _now()
        auth = bao_elevate.kubernetes_auth(addr, headers, role, label, TIMEOUT)
        _tokens[key] = (auth['client_token'], asked + _usable_seconds(auth.get('lease_duration')))
        return auth['client_token'], False


def _usable_seconds(lease):
    """How long a token with LEASE seconds is reused. Without a lease it is used once."""
    if not isinstance(lease, int) or lease <= 0:
        return 0
    return lease - min(MARGIN, lease / 5)
