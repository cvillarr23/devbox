"""The macOS Keychain through a mocked `security` command, and one real round trip on the macOS CI runner."""
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'app'))
from devbox.secrets import keychain

KEY = 'sk-or-v1-KEYCHAINKEY0123456789'


class FakeSecurity:
    """subprocess.run standing in for `security`: generic passwords by service, and the calls made."""

    def __init__(self):
        self.items, self.calls, self.exit, self.stores = {}, [], 0, True

    def __call__(self, argv, input=None, **kwargs):
        self.calls.append((argv, input))
        assert kwargs['timeout'] == keychain.TIMEOUT
        if self.exit:
            return subprocess.CompletedProcess(argv, self.exit, '', 'security: ' + KEY)
        if argv == ['security', '-i']:
            words = input.split()
            if self.stores:
                self.items[words[words.index('-s') + 1]] = bytes.fromhex(words[words.index('-X') + 1]).decode()
            return subprocess.CompletedProcess(argv, 0, '', '')
        value = self.items.get(argv[argv.index('-s') + 1])
        if value is None:
            return subprocess.CompletedProcess(argv, 44, '', 'could not be found')
        return subprocess.CompletedProcess(argv, 0, value + '\n', '')


@pytest.fixture
def security(monkeypatch):
    fake = FakeSecurity()
    monkeypatch.setattr(sys, 'platform', 'darwin')
    monkeypatch.setattr(keychain.subprocess, 'run', fake)
    return fake


def test_write_sends_the_key_on_stdin_only_and_read_returns_it(security):
    keychain.write('devbox-openrouter', KEY)
    assert keychain.read('devbox-openrouter') == KEY
    argv, stdin = security.calls[0]
    assert argv == ['security', '-i']
    assert stdin == 'add-generic-password -U -s devbox-openrouter -a devbox -X %s\n' % KEY.encode().hex()
    assert security.calls[-1][0] == ['security', 'find-generic-password', '-s', 'devbox-openrouter', '-w']
    assert all(KEY not in ' '.join(argv) for argv, _ in security.calls)


def test_no_item_is_missing(security):
    with pytest.raises(keychain.Missing, match='no Keychain item'):
        keychain.read('devbox-nope')


@pytest.mark.parametrize('code,words', [(36, 'locked'), (51, 'exit 51')])
def test_a_failing_security_never_repeats_its_output(security, code, words):
    security.exit = code
    for call in (lambda: keychain.read('s'), lambda: keychain.write('s', KEY)):
        with pytest.raises(keychain.Failed, match=words) as exc:
            call()
        assert KEY not in str(exc.value)


@pytest.mark.parametrize('error', [subprocess.TimeoutExpired(['security'], 10), FileNotFoundError('security')])
def test_a_security_that_hangs_or_is_absent_fails_cleanly(security, monkeypatch, error):
    def run(*args, **kwargs):
        raise error
    monkeypatch.setattr(keychain.subprocess, 'run', run)
    with pytest.raises(keychain.Failed):
        keychain.read('s')


def test_a_write_that_stores_nothing_is_reported(security):
    security.stores = False
    with pytest.raises(keychain.Failed, match='did not store'):
        keychain.write('s', KEY)


@pytest.mark.parametrize('key', ['', 'two words', 'line\nbreak', 'é' * 8, 'x' * 1025])
def test_only_a_plain_one_line_key_is_written(security, key):
    with pytest.raises(ValueError):
        keychain.write('s', key)
    assert security.calls == []


def test_only_macos_has_it(monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'linux')
    assert not keychain.available()
    for call in (lambda: keychain.read('s'), lambda: keychain.write('s', KEY)):
        with pytest.raises(keychain.Failed, match='native macOS'):
            call()


@pytest.mark.skipif(sys.platform != 'darwin' or not os.environ.get('GITHUB_ACTIONS'),
                    reason="writes to the login Keychain, so only on CI's throwaway Mac")
def test_round_trip_through_the_real_security_command():
    """What the fake assumes of `security -i`, -X and -U."""
    service = 'devbox-ci-' + uuid.uuid4().hex
    try:
        for key in (KEY, 'sk-"quoted"\\back$lash;' + 'x' * (keychain.MAX_KEY - 22)):
            keychain.write(service, key)
            assert keychain.read(service) == key
    finally:
        subprocess.run(['security', 'delete-generic-password', '-s', service], capture_output=True, timeout=10)
    with pytest.raises(keychain.Missing):
        keychain.read(service)
