import pytest

from devbox import redact

SECRETS = [
    'Authorization: Bearer abcdef1234567890XYZ',
    'jwt ' + 'ey' + 'JhbGciOiJIUzI1NiJ9.' + 'ey' + 'JzdWIiOiIxMjM0NTYifQ.SflKxwRJSMeKKF2QT4fw',
    'key sk-' + 'ant-api03-AbCdEfGhIjKlMnOp',
    'gh ghp_' + 'a1B2c3D4e5F6g7H8i9J0k1L2m3',
    'pat github_pat_' + '11ABCDEFG0abcdefghij_KLMNOPQRSTUV',
    '-----' + 'BEGIN OPENSSH PRIVATE KEY' + '-----\nb3BlbnNzaC1rZXktdjEAAAAA\n-----' + 'END OPENSSH PRIVATE KEY' + '-----',
    'API_TOKEN=hunter2hunter2',
    'password: "correct horse"',
    'AK' + 'IAABCDEFGHIJKLMNOP',
]


@pytest.mark.parametrize('secret', SECRETS)
def test_known_secrets_do_not_survive(secret):
    out = redact.redact(f'before {secret} after')
    assert 'hunter2' not in out and 'correct horse' not in out
    for fragment in ('abcdef1234567890XYZ', 'SflKxwRJSMeKKF2QT4fw', 'AbCdEfGhIjKlMnOp', 'a1B2c3D4e5F6',
                     '11ABCDEFG0', 'b3BlbnNzaC1r', 'IAABCDEFGHIJKLMNOP'):
        assert fragment not in out
    assert out.startswith('before') and out.endswith('after')


def test_env_names_decide_redaction():
    env = {'GH_TOKEN': 'x', 'MY_SECRET': 'x', 'API_KEY': 'x', 'DB_PASSWORD': 'x', 'AUTH_HEADER': 'x',
           'SESSION_COOKIE': 'x', 'PATH': '/usr/bin', 'HOME': '/Users/ada'}
    out = redact.redact_env(env)
    assert [k for k, v in out.items() if v == redact.REDACTED] == [
        'GH_TOKEN', 'MY_SECRET', 'API_KEY', 'DB_PASSWORD', 'AUTH_HEADER', 'SESSION_COOKIE']
    assert out['PATH'] == '/usr/bin'


def test_email_keeps_only_the_domain():
    assert redact.redact('mail ada.l@example.co.uk now') == 'mail <redacted>@example.co.uk now'


@pytest.mark.parametrize('before, after', [('/Users/ada/code/x', '~/code/x'), ('cwd=/home/bob', 'cwd=~'),
                                          ('/Users/Shared/x', '/Users/Shared/x')])
def test_home_paths_become_tilde(before, after):
    assert redact.redact(before) == after


def test_urls_masked_only_on_request():
    text = 'GET https://intranet.corp:8443/a?b=1 failed; see https://github.com/cvillarr23/devbox'
    assert redact.redact(text) == text
    masked = redact.redact(text, mask_urls=True)
    assert 'intranet' not in masked and 'https://github.com/cvillarr23/devbox' in masked


def test_url_hosts_match_exactly_or_by_dot_suffix():
    text = ' '.join(f'https://{host}/x' for host in ('evilgithub.com', 'notlocalhost', 'api.github.com', 'github.com',
                                                    'localhost'))
    masked = redact.redact(text, mask_urls=True)
    assert 'evilgithub' not in masked and 'notlocalhost' not in masked
    assert 'https://api.github.com/x' in masked and 'https://github.com/x' in masked and 'https://localhost/x' in masked


def test_redaction_is_idempotent():
    text = '\n'.join(SECRETS) + '\n/Users/ada x@y.com'
    once = redact.redact(text, mask_urls=True)
    assert redact.redact(once, mask_urls=True) == once


@pytest.mark.parametrize('login', ['ada:hunter2@', 'hunter2@', 'ada:p@hunter2@'])
def test_a_login_in_a_url_is_removed(login):
    out = redact.redact("unable to access 'https://%sgit.example.com/ada/dots.git/'" % login)
    assert out == "unable to access 'https://git.example.com/ada/dots.git/'"
