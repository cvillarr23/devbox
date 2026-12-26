"""Validated deployment targets and argument-only remote transports."""
import asyncio
import json
import os
import re
import shlex
import tempfile
import threading
from pathlib import Path
from urllib.parse import quote

import yaml

from devbox.store import devbox_store as store
from devbox.store import providers
from devbox.store import settings_registry

NAME = re.compile(r'^[a-zA-Z0-9_-]{1,64}$')
HELPER = '.local/share/devbox/remote.py'
REQUIRED = {'local': (), 'ssh': ('host',), 'kubernetes': ('namespace', 'selector', 'container')}
FLAGS = ('auto_bootstrap', 'claude_remote_control', 'claude_in_chrome')
LINK_LIMIT, LINK_LABEL_LIMIT = 8, 40
LINK_URL = re.compile(r'https?://\S+', re.IGNORECASE)
LINK_VALUES = ('namespace', 'pod', 'container', 'context', 'environment', 'session')
# Only lower-case words in braces are placeholders, so the JSON in a Grafana Explore URL stays as written.
PLACEHOLDER = re.compile(r'\{([a-z_]+)\}')
_writing = threading.Lock()  # one read-modify-write of the dashboard's file at a time


def default_name(targets):
    """The environment for new top-level sessions: the general.default_environment setting
    (DEVBOX_DEFAULT_ENVIRONMENT, else local.toml), else local."""
    name = settings_registry.get('general.default_environment') or 'local'
    if name not in targets:
        raise ValueError('default environment %s (DEVBOX_DEFAULT_ENVIRONMENT or general.default_environment) is not in the environments file (have: %s)' % (name, ', '.join(targets)))
    return name


def path():
    return Path(os.environ.get('DEVBOX_ENVIRONMENTS', '/etc/devbox/environments.yaml'))


def local_path():
    """Environments added in the dashboard. The environments file is often a read-only mount
    (compose, a ConfigMap) or tracked with comments, so devbox writes its own file beside its state."""
    return Path(store.state_dir()) / 'environments.local.yaml'


def load(file=None):
    """Every environment by name: local, then the environments file, then the dashboard's own file,
    each entry of a later file replacing one of the same name."""
    result = {'local': {'type': 'local'}}
    for source in ([Path(file)] if file else [path(), local_path()]):
        for name, config in _read(source).items():
            result[name] = validate(name, config)
    return result


def describe(targets, default):
    """The Settings page's list: each environment's configuration and which file it comes from."""
    overlay, base = _read(local_path()), _read(path())
    return [{'name': name, 'type': config['type'], 'default': name == default, 'config': config,
             'source': _source(name, overlay, base), 'shadows': name in overlay and name in base}
            for name, config in targets.items()]


def _source(name, overlay, base):
    if name in overlay:
        return 'dashboard'
    return 'environments file' if name in base else 'built in'


def _read(file):
    raw = yaml.safe_load(file.read_text()) if file.exists() else {}
    targets = (raw or {}).get('environments', {})
    if not isinstance(targets, dict):
        raise ValueError(f'{file}: environments must be a mapping')
    return targets


def validate(name, config):
    if not isinstance(name, str) or not NAME.fullmatch(name) or not isinstance(config, dict):
        raise ValueError('invalid environment name or configuration')
    kind = config.get('type')
    if kind not in REQUIRED:
        raise ValueError(f'{name}: unknown environment type')
    optional = ('context',) if kind == 'kubernetes' else ()
    for key in REQUIRED[kind] + optional:
        if key in optional and config.get(key) is None:
            continue
        value = config.get(key)
        if not isinstance(value, str) or not value or value.startswith('-') or '\n' in value or '\0' in value:
            raise ValueError(f'{name}: invalid {key}')
    for key in FLAGS:
        if not isinstance(config.get(key, False), bool):
            raise ValueError(f'{name}: {key} must be true or false')
    provider = config.get('default_provider')
    if provider is not None and not (isinstance(provider, str) and providers.ID.fullmatch(provider)):
        raise ValueError(f'{name}: default_provider must be a provider id')
    dirs = config.get('path', [])
    if (kind == 'local' and dirs) or not isinstance(dirs, list) or not all(
            isinstance(d, str) and d.startswith('/') and not any(c in d for c in ':\n\0') for d in dirs):
        raise ValueError(f'{name}: path must be a list of absolute directories on the target')
    if 'links' in config:
        _check_links(name, kind, config['links'])
    return dict(config)


def _check_links(name, kind, links):
    if kind != 'kubernetes':
        raise ValueError(f'{name}: links are for kubernetes environments only')
    if not isinstance(links, dict) or len(links) > LINK_LIMIT:
        raise ValueError(f'{name}: links must map at most {LINK_LIMIT} labels to URLs')
    for label, url in links.items():
        _check_link(name, label, url)


def _check_link(name, label, url):
    """A label holds no `=`, which separates it from its URL in the Settings editor."""
    if not isinstance(label, str) or not 0 < len(label) <= LINK_LABEL_LIMIT or any(c in label for c in '=\r\n\0'):
        raise ValueError(f'{name}: a link label is 1 to {LINK_LABEL_LIMIT} characters on one line, without =')
    if not isinstance(url, str) or not LINK_URL.fullmatch(url) or '\0' in url:
        raise ValueError(f'{name}: link {label} needs an http(s) URL without spaces')
    unknown = [word for word in PLACEHOLDER.findall(url) if word not in LINK_VALUES]
    if unknown:
        raise ValueError(f'{name}: link {label} has an unknown placeholder {{{unknown[0]}}}; '
                         f'known: {", ".join(LINK_VALUES)}')


def session_links(templates, values):
    """[{label, url}] for one session: each placeholder in TEMPLATES replaced by its percent-encoded value,
    empty when the session has none (the context of an in-cluster environment)."""
    def fill(match):
        return quote(str(values.get(match[1]) or ''), safe='')
    return [{'label': label, 'url': PLACEHOLDER.sub(fill, url)} for label, url in templates.items()]


def save(name, config):
    """Add or replace NAME in the dashboard's file. Only the keys devbox reads are kept,
    so the page can't store anything a hand-written file couldn't. The built-in local
    environment takes only a default_provider."""
    if name == 'local':
        return _save_local(config)
    if not isinstance(config, dict) or config.get('type') not in ('ssh', 'kubernetes'):
        raise ValueError('Only ssh and kubernetes environments can be added')
    allowed = REQUIRED[config['type']] + ('context', 'path', 'default_provider', 'links') + FLAGS + ('type',)
    config = validate(name, {k: v for k, v in config.items() if k in allowed and v not in (None, '', [], {})})
    with _writing:
        _write_local({**_read(local_path()), name: config})


def _save_local(config):
    """The local environment's one setting; without a default_provider it goes back to built in."""
    if not isinstance(config, dict) or config.get('type', 'local') != 'local':
        raise ValueError('The local environment is built in')
    provider = config.get('default_provider') or None
    with _writing:
        targets = _read(local_path())
        targets.pop('local', None)
        if provider:
            targets['local'] = validate('local', {'type': 'local', 'default_provider': provider})
        _write_local(targets)


def remove(name):
    """Drop NAME from the dashboard's file; one from the environments file shows through again."""
    with _writing:
        targets = _read(local_path())
        if name not in targets:
            raise ValueError(f'{name} is not an environment added in the dashboard')
        del targets[name]
        _write_local(targets)


def _write_local(targets):
    file = local_path()
    file.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=file.parent, prefix='.environments.local.')
    try:
        with os.fdopen(fd, 'w') as out:
            out.write('# Written by the devbox Settings page; environments here replace ones of the same name\n'
                      '# in %s.\n' % path())
            yaml.safe_dump({'environments': targets}, out, sort_keys=False, default_flow_style=False)
        os.replace(temp, file)
    except BaseException:
        os.unlink(temp)
        raise


async def run(argv, data=None, timeout=20):
    proc = await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.PIPE,
                                               stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(data), timeout)
    except BaseException:
        proc.kill()
        await proc.wait()
        raise
    if proc.returncode:
        raise RuntimeError(err.decode(errors='replace')[-2000:] or f'{argv[0]} exited {proc.returncode}')
    return out


async def run_tail(argv, limit, timeout=20):
    """Like run, but keeps only the last LIMIT bytes of stdout, so a huge output never sits in memory whole.
    Both pipes are drained at once, so a child filling stderr cannot stall."""
    proc = await asyncio.create_subprocess_exec(*argv, stdin=asyncio.subprocess.DEVNULL,
                                               stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)

    async def drain(stream, keep):
        tail = bytearray()
        while chunk := await stream.read(65536):
            tail.extend(chunk)
            del tail[:-keep]
        return bytes(tail)

    done = asyncio.gather(drain(proc.stdout, limit), drain(proc.stderr, 2000), proc.wait())
    try:
        out, err, _ = await asyncio.wait_for(asyncio.shield(done), timeout)  # a timeout leaves the readers running
    except BaseException:
        proc.kill()  # the readers keep draining until the pipes close, so the child never blocks on a full pipe
        await asyncio.gather(done, return_exceptions=True)
        raise
    if proc.returncode:
        raise RuntimeError(err.decode(errors='replace') or f'{argv[0]} exited {proc.returncode}')
    return out


SA_DIR = Path('/var/run/secrets/kubernetes.io/serviceaccount')
_incluster_kubeconfig = None


def _incluster_args():
    """Explicit in-cluster kubectl flags that never read KUBECONFIG or ~/.kube/config."""
    global _incluster_kubeconfig
    host, port = os.environ.get('KUBERNETES_SERVICE_HOST'), os.environ.get('KUBERNETES_SERVICE_PORT')
    if not host or not port:
        raise ValueError('In-cluster kubernetes environment needs KUBERNETES_SERVICE_HOST and KUBERNETES_SERVICE_PORT')
    token, ca = SA_DIR / 'token', SA_DIR / 'ca.crt'
    if not token.is_file() or not ca.is_file():
        raise ValueError(f'In-cluster kubernetes environment needs the ServiceAccount token mounted at {SA_DIR} '
                         '(automountServiceAccountToken: true or a projected token)')
    if _incluster_kubeconfig is None or not _incluster_kubeconfig.is_file():
        server = f'https://[{host}]:{port}' if ':' in host else f'https://{host}:{port}'
        doc = {'apiVersion': 'v1', 'kind': 'Config', 'current-context': 'in-cluster',
               'clusters': [{'name': 'in-cluster', 'cluster': {'server': server, 'certificate-authority': str(ca)}}],
               'users': [{'name': 'in-cluster', 'user': {'tokenFile': str(token)}}],
               'contexts': [{'name': 'in-cluster', 'context': {'cluster': 'in-cluster', 'user': 'in-cluster'}}]}
        directory = Path(tempfile.mkdtemp(prefix='devbox-kube-'))
        _incluster_kubeconfig = directory / 'config'
        _incluster_kubeconfig.write_text(json.dumps(doc))
    return ['--kubeconfig', str(_incluster_kubeconfig)]


def _context_args(config):
    # Without a context, never fall back to a kubeconfig that happens to be present.
    return ['--context', config['context']] if config.get('context') else _incluster_args()


async def resolve(config):
    config = dict(config)
    if config['type'] == 'kubernetes':
        out = await run(['kubectl', *_context_args(config), '-n', config['namespace'],
                         'get', 'pods', '-l', config['selector'], '-o', 'json'])
        pods = [p for p in json.loads(out)['items'] if not p['metadata'].get('deletionTimestamp')
                and p.get('status', {}).get('phase') == 'Running'
                and any(c.get('name') == config['container'] and c.get('ready')
                        for c in p.get('status', {}).get('containerStatuses', []))]
        if len(pods) != 1:
            raise ValueError(f'Expected one ready target pod, found {len(pods)}; narrow the selector')
        config.update(pod=pods[0]['metadata']['name'], pod_uid=pods[0]['metadata']['uid'])
    return config


def transport(config, command, tty=False):
    if config['type'] == 'ssh':
        return ['ssh', '-tt' if tty else '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=2',
                config['host'], shlex.join(command)]
    if config['type'] == 'kubernetes':
        return ['kubectl', *_context_args(config), '-n', config['namespace'],
                'exec', '-it' if tty else '-i', config['pod'], '-c', config['container'], '--', *command]
    return command


def with_path(config, command):
    """Run command with the environment's `path` directories ahead of PATH on the target.

    A non-interactive SSH login gets only the system PATH; on a Mac that misses Homebrew's
    python3, zellij and agent CLIs. The directories are an argument, never shell text."""
    if not config.get('path'):
        return command
    return ['sh', '-c', 'PATH="$1:$PATH"; export PATH; shift; exec "$@"', 'devbox', ':'.join(config['path']), *command]


def helper_command(config, *args):
    # The fixed shell fragment expands HOME remotely, independent of remote cwd.
    return with_path(config, ['sh', '-c', 'exec python3 "$HOME/.local/share/devbox/remote.py" "$@"', 'devbox', *args])
