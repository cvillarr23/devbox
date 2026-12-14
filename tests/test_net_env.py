import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'bin/devbox-net-env'
CA_VARS = ('SSL_CERT_FILE', 'REQUESTS_CA_BUNDLE', 'CURL_CA_BUNDLE', 'GIT_SSL_CAINFO', 'PIP_CERT',
           'NPM_CONFIG_CAFILE', 'CODEX_CA_CERTIFICATE')


def source(tmp_path, **env):
    """Source the script with `set -eu` like the entrypoints; return (returncode, env, stderr)."""
    base = {'PATH': '/usr/bin:/bin', 'DEVBOX_STATE_DIR': str(tmp_path / 'state')}
    result = subprocess.run(['sh', '-c', f'set -eu; . {SCRIPT}; env'], env={**base, **env},
                            capture_output=True, text=True)
    out = dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)
    return result.returncode, out, result.stderr


def test_nothing_set_changes_nothing(tmp_path):
    code, env, _ = source(tmp_path)
    assert code == 0
    for name in ('HTTPS_PROXY', 'https_proxy', 'NO_PROXY', 'NODE_USE_ENV_PROXY', 'NODE_EXTRA_CA_CERTS', *CA_VARS):
        assert name not in env


def test_proxy_case_mirrored_and_loopback_bypassed(tmp_path):
    code, env, _ = source(tmp_path, HTTPS_PROXY='http://proxy:3128', http_proxy='http://proxy:8080',
                          no_proxy='.corp.example')
    assert code == 0
    assert env['https_proxy'] == env['HTTPS_PROXY'] == 'http://proxy:3128'
    assert env['HTTP_PROXY'] == env['http_proxy'] == 'http://proxy:8080'
    assert env['NO_PROXY'] == env['no_proxy'] == '.corp.example,localhost,127.0.0.1,::1'
    assert env['NODE_USE_ENV_PROXY'] == '1'


def test_proxy_without_no_proxy(tmp_path):
    _, env, _ = source(tmp_path, HTTPS_PROXY='http://proxy:3128')
    assert env['NO_PROXY'] == 'localhost,127.0.0.1,::1'


def test_ca_bundle_combines_system_and_extra(tmp_path):
    system = tmp_path / 'system.pem'
    system.write_text('SYSTEM')
    extra = tmp_path / 'corp.pem'
    extra.write_text('CORP\n')
    code, env, _ = source(tmp_path, DEVBOX_CA_CERTS=str(extra), DEVBOX_SYSTEM_CA_BUNDLE=str(system))
    assert code == 0
    bundle = tmp_path / 'state/ca-bundle.pem'
    assert bundle.read_text() == 'SYSTEM\nCORP\n'
    for name in CA_VARS:
        assert env[name] == str(bundle)
    assert env['NODE_EXTRA_CA_CERTS'] == str(extra)


def test_user_values_are_kept(tmp_path):
    system = tmp_path / 'system.pem'
    system.write_text('SYSTEM')
    extra = tmp_path / 'corp.pem'
    extra.write_text('CORP')
    _, env, _ = source(tmp_path, DEVBOX_CA_CERTS=str(extra), DEVBOX_SYSTEM_CA_BUNDLE=str(system),
                       SSL_CERT_FILE='/mine.pem', NODE_EXTRA_CA_CERTS='/node.pem', NODE_USE_ENV_PROXY='0',
                       HTTPS_PROXY='http://proxy:3128')
    assert env['SSL_CERT_FILE'] == '/mine.pem'
    assert env['NODE_EXTRA_CA_CERTS'] == '/node.pem'
    assert env['NODE_USE_ENV_PROXY'] == '0'
    assert env['REQUESTS_CA_BUNDLE'] == str(tmp_path / 'state/ca-bundle.pem')


def test_missing_ca_file_fails_startup(tmp_path):
    code, _, err = source(tmp_path, DEVBOX_CA_CERTS=str(tmp_path / 'missing.pem'))
    assert code != 0
    assert 'DEVBOX_CA_CERTS' in err
