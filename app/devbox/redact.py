"""Strip secrets and personal details from text that leaves the machine.

Pure and dependency-free so `devbox report` and any later scrubber share one list of rules.
It is best effort: patterns catch known token formats, not proprietary content.
"""
import re

REDACTED = '<redacted>'
SECRET_NAME = re.compile(r'token|secret|key|password|passwd|auth|cookie|credential', re.IGNORECASE)

PRIVATE_KEY = re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)', re.DOTALL)
SECRET_PATTERNS = (
    re.compile(r'\bBearer\s+[A-Za-z0-9._~+/=-]{8,}', re.IGNORECASE),
    re.compile(r'\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*'),
    re.compile(r'\bsk-ant-[A-Za-z0-9_-]{8,}'),
    re.compile(r'\bgh[pousr]_[A-Za-z0-9]{20,}'),
    re.compile(r'\bgithub_pat_[A-Za-z0-9_]{20,}'),
    re.compile(r'\bhvs\.[A-Za-z0-9_-]{16,}'),
    re.compile(r'\bAKIA[0-9A-Z]{16}\b'),
    re.compile(r'\bdbxp_[A-Za-z0-9_-]{16,}'),  # a telemetry push token
    re.compile(r'\bdbxe_[A-Za-z0-9_-]{16,}'),  # a stats export token
)
ASSIGNMENT = re.compile(r'(?P<name>\b[A-Za-z0-9_.-]*(?:token|secret|key|password|passwd|auth|cookie|credential)[A-Za-z0-9_.-]*)'
                        r'(?P<sep>\s*[=:]\s*)(?P<value>"[^"\n]*"|\'[^\'\n]*\'|[^\s,;]+)', re.IGNORECASE)
URL_LOGIN = re.compile(r'(?<=://)[^/?#\s"\'<>]*@')  # user:password@ or token@ in a URL
EMAIL = re.compile(r'[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)')
HOME_PATH = re.compile(r'(?:/Users|/home)/(?!Shared\b)[^/\s"\'`:;,)\]]+')
URL = re.compile(r'\b([a-z][a-z0-9+.-]*)://(?:[^/@\s]*@)?([^/\s:?#"\'<>]+)(?::\d+)?[^\s"\'<>]*', re.IGNORECASE)
# Shapes the telemetry scanner also drops. `redact` doesn't use them: it keeps what it can read around a secret.
SLACK_TOKEN = re.compile(r'\bxox[abp]-[A-Za-z0-9-]{8,}')
HEX_RUN = re.compile(r'(?<![0-9A-Za-z])[0-9A-Fa-f]{20,}(?![0-9A-Za-z])')
BASE64_RUN = re.compile(r'[A-Za-z0-9+/]{32,}={0,2}')
IPV4 = re.compile(r'(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])')
IPV6 = re.compile(r'(?<![\w:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![\w:])')
TLDS = ('com', 'net', 'org', 'io', 'dev', 'app', 'edu', 'gov', 'co', 'me', 'ai', 'cloud', 'xyz', 'info', 'biz', 'us',
        'uk', 'de', 'fr', 'nl', 'eu', 'ch', 'se', 'no', 'jp', 'cn', 'ru', 'in', 'au', 'ca', 'local', 'lan', 'home',
        'internal', 'corp', 'intranet', 'localdomain')
HOSTNAME = re.compile(r'(?<![\w.-])(?:[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?\.)+(?:%s)(?![\w-])' % '|'.join(TLDS),
                      re.IGNORECASE)
ABSOLUTE_PATH = re.compile(r'(?<![\w:/.~-])/[\w.~-]+|(?<!\w)~/|\b[A-Za-z]:\\')
PUBLIC_HOSTS = ('github.com', 'githubusercontent.com', 'localhost', '127.0.0.1')



def redact_value(name, value):
    """VALUE, or a marker when the variable NAME says it holds a secret."""
    return REDACTED if SECRET_NAME.search(str(name)) else value


def redact_env(env):
    """Copy of an environment mapping with secret-named values replaced."""
    return {name: redact_value(name, value) for name, value in env.items()}


def _mask_url(match):
    host = match.group(2).lower()
    return match.group(0) if _public_host(host) else f'{match.group(1)}://<host>'


def _public_host(host):
    """An exact public host or a subdomain of one: `evilgithub.com` is not `github.com`."""
    return any(host == public or host.endswith('.' + public) for public in PUBLIC_HOSTS)


def redact(text, *, mask_urls=False):
    """TEXT with secrets, email local parts and home directories removed.

    `mask_urls` also hides the host of every non-GitHub URL, for free text such as
    error messages, where internal hostnames can appear.
    """
    text = PRIVATE_KEY.sub(REDACTED, text)
    for pattern in SECRET_PATTERNS:
        text = pattern.sub(REDACTED, text)
    text = URL_LOGIN.sub('', text)
    text = ASSIGNMENT.sub(lambda m: m.group('name') + m.group('sep') + REDACTED, text)
    text = EMAIL.sub(lambda m: f'{REDACTED}@{m.group(1)}', text)
    text = HOME_PATH.sub('~', text)
    return URL.sub(_mask_url, text) if mask_urls else text
