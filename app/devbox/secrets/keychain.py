"""The macOS Keychain's generic passwords, through the `security` command.

Only a gateway run as the user on a Mac (a native install) has one: a container and Linux don't.
Stdlib only and Python 3.10: key_ref, which is in the remote helper bundle, imports it.
No error message carries a key or anything `security` printed.
"""
import subprocess
import sys

TIMEOUT = 10
ACCOUNT = 'devbox'
# `security -i` reads a line into a fixed buffer, and the key goes on that line in hex.
MAX_KEY = 1024
_NOT_FOUND = 44
_NO_INTERACTION = 36


class Missing(RuntimeError):
    """No item of that service."""


class Failed(RuntimeError):
    """The Keychain couldn't be read or written."""


def available():
    return sys.platform == 'darwin'


def read(service):
    """The password of the generic-password item of SERVICE."""
    result = _security(['find-generic-password', '-s', service, '-w'])
    if result.returncode == _NOT_FOUND:
        raise Missing('there is no Keychain item for the service %s' % service)
    _check(result, 'reading')
    value = result.stdout.removesuffix('\n')
    if not value:
        raise Missing('the Keychain item for the service %s is empty' % service)
    return value


def write(service, key):
    """Add or replace the item of SERVICE. The command goes to `security -i` on stdin, so the key is never
    in a process's arguments, and is read back because `-i` doesn't reliably exit with its command's status."""
    if not 0 < len(key) <= MAX_KEY or not all('!' <= c <= '~' for c in key):
        raise ValueError('A key saved to the Keychain is up to %d plain characters with no spaces' % MAX_KEY)
    command = 'add-generic-password -U -s %s -a %s -X %s\n' % (service, ACCOUNT, key.encode().hex())
    _check(_security(['-i'], command), 'writing')
    if _stored(service) != key:
        raise Failed('the Keychain did not store the key under the service %s' % service)


def _stored(service):
    try:
        return read(service)
    except Missing:
        return None


def _security(args, stdin=None):
    if not available():
        raise Failed('the Keychain is only available on a native macOS install, not on Linux or in Docker')
    try:
        return subprocess.run(['security', *args], input=stdin, capture_output=True, text=True,
                              errors='replace', timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        raise Failed('the Keychain did not answer in %d seconds: is it waiting for a password prompt?' % TIMEOUT) from None
    except OSError as exc:
        raise Failed('the security command could not be run (%s)' % type(exc).__name__) from None


def _check(result, doing):
    if result.returncode == _NO_INTERACTION:
        raise Failed('the Keychain is locked: unlock it (`security unlock-keychain`) from the account devbox runs as')
    if result.returncode:
        raise Failed('%s the Keychain failed (security exit %d)' % (doing, result.returncode))
