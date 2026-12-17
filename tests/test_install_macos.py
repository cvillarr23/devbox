"""scripts/install-macos.sh against temp files: the friendly-hostname edits (/etc/hosts and the Caddyfile),
release verification, rollback and unattended runs."""
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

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
    assert 'devbox.mac {' in site and 'tls internal' in site
    # macOS refuses a non-root bind of 127.0.0.1:443, so no `bind`; only loopback clients get through.
    assert 'bind ' not in site and '@remote not remote_ip 127.0.0.1/8 ::1' in site and 'abort @remote' in site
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


def test_caddy_ca_is_ready_only_with_root_and_intermediate_keys(mac):
    pki = mac / 'Library/Application Support/Caddy/pki/authorities/local'
    pki.mkdir(parents=True)
    for name in ('root.crt', 'root.key', 'intermediate.crt'):
        (pki / name).write_text('x')
    assert sh('caddy_ca_ready && echo ready || echo waiting', mac).stdout.strip() == 'waiting'
    (pki / 'intermediate.key').write_text('x')
    assert sh('caddy_ca_ready && echo ready || echo waiting', mac).stdout.strip() == 'ready'


def test_caddy_trust_is_retried_and_skipped_in_ci(mac):
    retry = 'sleep() { :; }; n=0; caddy() { n=$((n+1)); [ $n -ge 3 ]; }; trust_caddy_ca; echo $n'
    assert sh(retry, mac).stdout.strip() == '3'
    skip = 'caddy() { echo ran; }; CI=true trust_caddy_ca'
    assert 'ran' not in sh(skip, mac).stdout


def run(code, tmp_path, **env):
    """Run CODE with the script sourced; unlike sh it returns failures too."""
    env = {'PATH': f'{Path(shutil.which("minisign") or "/bin").parent}:/usr/bin:/bin', 'HOME': str(tmp_path),
           'BREW': str(tmp_path / 'brew'), 'DEVBOX_HOSTS_FILE': str(tmp_path / 'hosts'), **env}
    return subprocess.run(['bash', '-c', f'source {SCRIPT}; {STUBS}{code}'], env=env, capture_output=True, text=True)


needs_minisign = pytest.mark.skipif(not shutil.which('minisign'), reason='minisign is not installed')


def sign(key, path):
    """Sign PATH as the release workflow does, with a new Ed25519 KEY; return its public key."""
    # minisign 2 makes post-quantum keys unless told -E; 0.11 (Ubuntu's) makes Ed25519 ones and has no -E
    ed25519 = ['-E'] if '-E' in subprocess.run(['minisign', '-h'], capture_output=True, text=True).stdout else []
    subprocess.run(['minisign', '-G', *ed25519, '-W', '-p', f'{key}.pub', '-s', key], check=True, capture_output=True)
    subprocess.run(['minisign', '-S', '-s', key, '-x', f'{path}.minisig', '-m', path], check=True, capture_output=True)
    return Path(f'{key}.pub').read_text().splitlines()[1]


@pytest.fixture
def release(tmp_path):
    """A signed v9.9.9 the way .github/workflows/release-assets.yaml publishes it, served from disk."""
    src = tmp_path / 'src/devbox-9.9.9'
    (src / 'app').mkdir(parents=True)
    (src / 'app/native_install.py').write_text('# release\n')
    assets = tmp_path / 'releases/v9.9.9'
    assets.mkdir(parents=True)
    subprocess.run(['tar', '-czf', assets / 'devbox-9.9.9.tar.gz', '-C', src.parent, src.name], check=True)
    subprocess.run('sha256sum devbox-9.9.9.tar.gz > SHA256SUMS', shell=True, cwd=assets, check=True)
    pubkey = sign(tmp_path / 'key', assets / 'SHA256SUMS')
    return SimpleNamespace(assets=assets, env={'DEVBOX_RELEASE_BASE': f'file://{tmp_path}/releases',
                                               'DEVBOX_MINISIGN_PUBKEY': pubkey})


@needs_minisign
def test_a_signed_release_is_verified_then_unpacked(release, tmp_path):
    result = run(f'version=9.9.9; fetch_release {tmp_path}/out', tmp_path, **release.env)
    assert result.returncode == 0, result.stderr
    assert (tmp_path / 'out/app/native_install.py').read_text() == '# release\n'


@needs_minisign
def test_a_tarball_that_does_not_match_its_checksum_is_refused(release, tmp_path):
    (release.assets / 'devbox-9.9.9.tar.gz').write_bytes(b'tampered')
    result = run(f'version=9.9.9; status_file={tmp_path}/status.json; fetch_release {tmp_path}/out', tmp_path, **release.env)
    assert result.returncode == 1 and 'does not match its checksum' in result.stderr
    assert not (tmp_path / 'out/app').exists()
    assert json.loads((tmp_path / 'status.json').read_text())['state'] == 'failed'


@needs_minisign
@pytest.mark.parametrize('flag', ['require_verified', 'unattended'])
def test_an_unattended_or_required_verification_ignores_a_key_from_the_environment(release, tmp_path, flag):
    result = run(f'version=9.9.9; {flag}=1; fetch_release {tmp_path}/out', tmp_path, **release.env)
    assert result.returncode == 1 and 'not signed by devbox' in result.stderr


@needs_minisign
def test_checksums_signed_by_another_key_are_refused(release, tmp_path):
    sign(tmp_path / 'other', release.assets / 'SHA256SUMS')
    result = run(f'version=9.9.9; fetch_release {tmp_path}/out', tmp_path, **release.env)
    assert result.returncode == 1 and 'not signed by devbox' in result.stderr


def test_a_release_without_checksums_is_refused_when_verification_is_required(tmp_path):
    env = {'DEVBOX_RELEASE_BASE': f'file://{tmp_path}/releases', 'DEVBOX_MINISIGN_PUBKEY': 'x'}
    result = run(f'version=0.2.10; require_verified=1; fetch_release {tmp_path}/out', tmp_path, **env)
    assert result.returncode == 1 and 'unverified' in result.stderr
    by_hand = run(f'version=0.2.10; curl() {{ return 1; }}; fetch_release {tmp_path}/out', tmp_path, **env)
    assert 'WARNING: v0.2.10 has no signed checksums' in by_hand.stderr


ROLLOUT = ('activate() { active=$1; echo "activate $1" >> "$HOME/calls"; }; start_gateway() { :; }; stop_gateway() { :; }; '
           'healthy() { [ "$active" != v2.0.0 ]; }; ')


def test_a_release_that_does_not_come_up_is_rolled_back(tmp_path):
    (tmp_path / 'Library/Application Support/devbox/releases/v2.0.0').mkdir(parents=True)
    code = (f'{ROLLOUT}status_file=$HOME/status.json name=v2.0.0 previous_name=v1.0.0; '
            'start "$name" || roll_back')
    result = run(code, tmp_path)
    assert result.returncode == 3, result.stderr
    assert (tmp_path / 'calls').read_text() == 'activate v2.0.0\nactivate v1.0.0\n'
    assert not (tmp_path / 'Library/Application Support/devbox/releases/v2.0.0').exists()
    status = json.loads((tmp_path / 'status.json').read_text())
    assert (status['from'], status['to'], status['state']) == ('v1.0.0', 'v2.0.0', 'rolled_back')
    assert 'did not start' in status['error']


def test_a_first_install_that_does_not_come_up_has_nothing_to_roll_back_to(tmp_path):
    result = run(f'{ROLLOUT}status_file=$HOME/status.json name=v2.0.0 previous_name=; start "$name" || roll_back', tmp_path)
    assert result.returncode == 1 and json.loads((tmp_path / 'status.json').read_text())['state'] == 'failed'


def test_unattended_never_asks_for_sudo(mac):
    no_password = 'sudo() { [ "$1" = -n ] && return 1; "$@"; }; unattended=1; '
    unchanged = run(f'{no_password}set_hosts', mac)
    assert unchanged.returncode == 0, unchanged.stderr
    changed = run(f'{no_password}set_hosts devbox.mac', mac)
    assert changed.returncode == 1 and 'needs sudo' in changed.stderr
    assert 'devbox.mac' not in (mac / 'hosts').read_text()


def test_an_unchanged_friendly_hostname_does_not_restart_caddy(mac):
    stubs = ('brew() { case $1 in --prefix) echo "$BREW" ;; services) echo restart >> "$HOME/calls" ;; esac; }; '
             'caddy() { :; }; security() { :; }; hostname_answers() { :; }; wait_for_caddy_ca() { :; }; '
             'hostname=devbox.mac port=7680; ')
    for _ in range(2):
        result = run(f'{stubs}setup_hostname', mac)
        assert result.returncode == 0, result.stderr
    assert (mac / 'calls').read_text() == 'restart\n'


# launchctl stub: bootstrap fails with error 5 the first $FAILS times, as it does while bootout is still
# tearing the old gateway down; print says the job is loaded the first $LINGER times it is asked.
LAUNCHCTL = ('sleep() { :; }; id() { echo 501; }; '
             'launchctl() { echo "$*" >> "$HOME/launchctl"; case $1 in '
             'bootstrap) n=$(grep -c "^bootstrap" "$HOME/launchctl"); '
             '[ "$n" -gt "${FAILS:-0}" ] || { echo "Bootstrap failed: 5: Input/output error" >&2; return 5; } ;; '
             'print) case $2 in */*/*) [ "$(grep -c "^print .*/.*/" "$HOME/launchctl")" -gt "${LINGER:-0}" ] && return 113 ;; user/*) ;; *) [ -z "${NO_GUI:-}" ] || return 113 ;; esac; return 0 ;; esac; }; ')


def test_bootstrap_is_retried_while_the_old_gateway_is_still_going_away(tmp_path):
    result = run(f'{LAUNCHCTL}start_gateway', tmp_path, FAILS='3')
    assert result.returncode == 0, result.stderr
    calls = (tmp_path / 'launchctl').read_text().splitlines()
    assert [c for c in calls if c.startswith('bootstrap')] == ['bootstrap gui/501 ' + str(tmp_path / 'Library/LaunchAgents/io.github.cvillarr23.devbox.plist')] * 4
    assert calls[-1] == 'kickstart gui/501/io.github.cvillarr23.devbox'


def test_an_ssh_only_login_uses_the_user_domain(tmp_path):
    result = run(f'{LAUNCHCTL}start_gateway', tmp_path, NO_GUI='1')
    assert result.returncode == 0, result.stderr
    assert (tmp_path / 'launchctl').read_text().splitlines()[-1] == 'kickstart user/501/io.github.cvillarr23.devbox'


def test_a_bootstrap_that_keeps_failing_says_why(tmp_path):
    result = run(f'{LAUNCHCTL}start_gateway || echo "error: $start_error"', tmp_path, FAILS='99')
    assert 'error: launchctl could not load' in result.stdout
    assert 'Bootstrap failed: 5' in result.stdout


def test_stop_waits_until_launchd_has_let_go_of_the_gateway(tmp_path):
    result = run(f'{LAUNCHCTL}stop_gateway', tmp_path, LINGER='5')
    assert result.returncode == 0, result.stderr
    calls = (tmp_path / 'launchctl').read_text().splitlines()
    assert calls[0] == 'bootout gui/501/io.github.cvillarr23.devbox'
    assert sum(c.startswith('print gui/') for c in calls) == 6


def test_a_rollback_names_the_step_that_failed(tmp_path):
    (tmp_path / 'Library/Application Support/devbox/releases/v2.0.0').mkdir(parents=True)
    code = ('activate() { active=$1; }; stop_gateway() { :; }; healthy() { :; }; '
            'start_gateway() { [ "$active" != v2.0.0 ] || { start_error="launchctl could not load x"; return 1; }; }; '
            'status_file=$HOME/status.json name=v2.0.0 previous_name=v1.0.0; start "$name" || roll_back')
    result = run(code, tmp_path)
    assert result.returncode == 3, result.stderr
    error = json.loads((tmp_path / 'status.json').read_text())['error']
    assert error == 'v2.0.0 did not start: launchctl could not load x'
