"""scripts/install-macos.sh's friendly-hostname edits: /etc/hosts and the Caddyfile, against temp files."""
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / 'scripts/install-macos.sh'
STUBS = 'sudo() { "$@"; }; dscacheutil() { :; }; killall() { :; }; brew() { [ "$1" = --prefix ] && echo "$BREW" || :; }; '


def sh(code, tmp_path):
    env = {'PATH': '/usr/bin:/bin', 'HOME': str(tmp_path), 'BREW': str(tmp_path / 'brew'),
           'DEVBOX_HOSTS_FILE': str(tmp_path / 'hosts')}
    result = subprocess.run(['bash', '-c', f'source {SCRIPT}; {STUBS}{code}'], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return result


@pytest.fixture
def mac(tmp_path):
    (tmp_path / 'hosts').write_text('127.0.0.1 localhost\n10.0.0.5 nas.home\n')
    (tmp_path / 'brew/etc').mkdir(parents=True)
    return tmp_path


def test_hosts_block_is_added_once_replaced_and_removed(mac):
    hosts = mac / 'hosts'
    sh('set_hosts devbox.mac; set_hosts devbox.mac', mac)
    text = hosts.read_text()
    assert text.count('127.0.0.1 devbox.mac') == 1 and '::1 devbox.mac' in text and '10.0.0.5 nas.home' in text
    sh('set_hosts devbox.test', mac)
    assert 'devbox.mac' not in hosts.read_text() and hosts.read_text().count('devbox.test') == 2
    sh('set_hosts', mac)
    assert hosts.read_text() == '127.0.0.1 localhost\n10.0.0.5 nas.home\n'


def test_caddy_site_is_imported_into_the_users_caddyfile_and_removed(mac):
    caddyfile = mac / 'brew/etc/Caddyfile'
    caddyfile.write_text('mine.test {\n\trespond "hi"\n}\n')
    sh('set_caddy_site devbox.mac 7681; set_caddy_site devbox.mac 7681', mac)
    site = (mac / 'brew/etc/devbox.caddy').read_text()
    assert 'devbox.mac {' in site and 'bind 127.0.0.1 ::1' in site and 'tls internal' in site
    assert 'reverse_proxy 127.0.0.1:7681' in site
    assert caddyfile.read_text().count(f'import {mac}/brew/etc/devbox.caddy') == 1
    assert caddyfile.read_text().startswith('mine.test {')
    sh('set_caddy_site', mac)
    assert not (mac / 'brew/etc/devbox.caddy').exists()
    assert caddyfile.read_text().strip() == 'mine.test {\n\trespond "hi"\n}'


@pytest.mark.parametrize('name,ok', [('devbox.mac', True), ('a-b.c.d', True), ('localhost', False),
                                     ('devbox', False), ('Devbox.mac', False), ('-x.mac', False), ('x.mac;rm', False)])
def test_hostname_must_be_a_plain_dns_name(name, ok, tmp_path):
    result = subprocess.run(['bash', '-c', f'name=$1; set --; source {SCRIPT}; valid_hostname "$name"', 'sh', name],
                            capture_output=True)
    assert (result.returncode == 0) is ok
